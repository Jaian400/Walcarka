"""Page-switch spike analysis and XCharts cold/warm rebuild profiling for v0.8.2."""

from __future__ import annotations

import statistics
from collections import defaultdict

from analysis_common import (
    DEVICES,
    RESULTS_DIR,
    discover_runs,
    format_mean_median,
    format_min_max,
    format_pl_number,
    quantile,
    read_semicolon_csv,
    write_bar_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "page_switch"


def main() -> None:
    runs = discover_runs()
    switch_instances = []
    placement_instances = []
    rebuild_instances = []
    layout_by_chart = defaultdict(list)

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]

        # 1. frame_spike_samples: PAGE_SWITCH_V082 + placement locks
        if run["frame_spike_path"]:
            batches = defaultdict(list)
            for row in read_semicolon_csv(run["frame_spike_path"]):
                batches[(int(row["BatchId"]), row["EventTag"], row["Context"])].append(row)

            for (bid, tag, ctx), rows in sorted(batches.items()):
                if tag not in ("PAGE_SWITCH_V082", "MANUAL_PLACEMENT_CONFIRM", "QR_PLACEMENT_LOCK"):
                    continue
                span = float(rows[0]["SpanDuration_ms"])
                heap = float(rows[0]["ManagedHeapDelta_KB"])
                before_ft = [float(r["FrameTime_ms"]) for r in rows if r["Phase"] == "BEFORE" and isinstance(r.get("FrameTime_ms"), (int, float))]
                near_ft = [
                    float(r["FrameTime_ms"])
                    for r in rows
                    if r["Phase"] != "BOUNDARY"
                    and isinstance(r.get("BatchElapsedMs"), (int, float))
                    and -5.0 <= float(r["BatchElapsedMs"]) <= 100.0
                    and isinstance(r.get("FrameTime_ms"), (int, float))
                ]
                rec = {
                    "device": device,
                    "run_id": run_id,
                    "batch_id": bid,
                    "event_tag": tag,
                    "context": ctx,
                    "span_duration_ms": span,
                    "managed_heap_delta_kb": heap,
                    "before_median_frame_time_ms": statistics.median(before_ft) if before_ft else None,
                    "near_max_frame_time_ms": max(near_ft) if near_ft else None,
                    "exceeds_72hz_budget": (max(near_ft) > 13.889) if near_ft else False,
                    "exceeds_27_78ms": (max(near_ft) > 27.778) if near_ft else False,
                }
                if tag == "PAGE_SWITCH_V082":
                    switch_instances.append(rec)
                else:
                    placement_instances.append(rec)

        # 2. chart_profiler_mr: Cold vs Warm REBUILD + LateUpdateLayout per chart
        if run["chart_profiler_path"]:
            seen_charts = set()
            for row in read_semicolon_csv(run["chart_profiler_path"]):
                rtype = row.get("RecordType", "")
                chart = row.get("ChartObject", "")
                if rtype == "REBUILD":
                    kind = "cold" if chart not in seen_charts else "warm"
                    seen_charts.add(chart)
                    rebuild_instances.append({
                        "device": device,
                        "run_id": run_id,
                        "chart_object": chart,
                        "mode": row.get("Mode", ""),
                        "primary_metric": row.get("PrimaryMetric", ""),
                        "series_count": row.get("SeriesCount"),
                        "points_processed": row.get("PointsProcessed"),
                        "rebuild_kind": kind,
                        "api_time_ms": row.get("RebuildOrAppendApi_ms"),
                        "managed_heap_delta_kb": row.get("ManagedHeapDelta_KB"),
                    })
                elif rtype == "WINDOW_1S":
                    frames = row.get("WindowFrames")
                    lu = row.get("LateUpdateLayout_ms")
                    if isinstance(frames, (int, float)) and frames >= 30 and isinstance(lu, (int, float)):
                        layout_by_chart[(device, chart)].append(lu / frames)

    # Summarize PAGE_SWITCH_V082 by device
    ps_summary = []
    ps_lookup = {}
    for device in DEVICES:
        sub = [r for r in switch_instances if r["device"] == device]
        if not sub:
            continue
        spans = [r["span_duration_ms"] for r in sub]
        spikes = [r["near_max_frame_time_ms"] for r in sub if r["near_max_frame_time_ms"] is not None]
        heaps = [r["managed_heap_delta_kb"] for r in sub]
        row = {
            "device": device,
            "n_switches": len(sub),
            "mean_span_ms": statistics.fmean(spans),
            "median_span_ms": statistics.median(spans),
            "p95_span_ms": quantile(spans, 0.95),
            "min_span_ms": min(spans),
            "max_span_ms": max(spans),
            "mean_spike_ms": statistics.fmean(spikes),
            "median_spike_ms": statistics.median(spikes),
            "p95_spike_ms": quantile(spikes, 0.95),
            "min_spike_ms": min(spikes),
            "max_spike_ms": max(spikes),
            "pct_over_13_89ms": 100.0 * sum(r["exceeds_72hz_budget"] for r in sub) / len(sub),
            "pct_over_27_78ms": 100.0 * sum(r["exceeds_27_78ms"] for r in sub) / len(sub),
            "mean_heap_kb": statistics.fmean(heaps),
            "median_heap_kb": statistics.median(heaps),
        }
        ps_summary.append(row)
        ps_lookup[device] = row

    # Summarize Cold vs Warm REBUILD by (device, rebuild_kind)
    rb_summary = []
    rb_lookup = {}
    for device in DEVICES:
        for kind in ("cold", "warm"):
            sub = [r for r in rebuild_instances if r["device"] == device and r["rebuild_kind"] == kind]
            if not sub:
                continue
            apis = [r["api_time_ms"] for r in sub if isinstance(r.get("api_time_ms"), (int, float))]
            heaps = [r["managed_heap_delta_kb"] for r in sub if isinstance(r.get("managed_heap_delta_kb"), (int, float))]
            row = {
                "device": device,
                "rebuild_kind": kind,
                "n_rebuilds": len(sub),
                "mean_api_ms": statistics.fmean(apis),
                "median_api_ms": statistics.median(apis),
                "min_api_ms": min(apis),
                "max_api_ms": max(apis),
                "mean_heap_kb": statistics.fmean(heaps),
                "median_heap_kb": statistics.median(heaps),
                "max_heap_kb": max(heaps),
            }
            rb_summary.append(row)
            rb_lookup[(device, kind)] = row

    # Per-chart summary across all 11 charts
    chart_rows = []
    for device in DEVICES:
        charts = sorted({r["chart_object"] for r in rebuild_instances if r["device"] == device})
        for chart in charts:
            cold = [r for r in rebuild_instances if r["device"] == device and r["chart_object"] == chart and r["rebuild_kind"] == "cold"]
            warm = [r for r in rebuild_instances if r["device"] == device and r["chart_object"] == chart and r["rebuild_kind"] == "warm"]
            lu_vals = layout_by_chart.get((device, chart), [])
            chart_rows.append({
                "device": device,
                "chart_object": chart,
                "mode": cold[0]["mode"] if cold else "",
                "series_count": cold[0]["series_count"] if cold else None,
                "cold_n": len(cold),
                "cold_mean_api_ms": statistics.fmean(r["api_time_ms"] for r in cold) if cold else None,
                "cold_mean_heap_kb": statistics.fmean(r["managed_heap_delta_kb"] for r in cold) if cold else None,
                "warm_n": len(warm),
                "warm_mean_api_ms": statistics.fmean(r["api_time_ms"] for r in warm) if warm else None,
                "warm_mean_heap_kb": statistics.fmean(r["managed_heap_delta_kb"] for r in warm) if warm else None,
                "late_update_ms_per_frame": statistics.fmean(lu_vals) if lu_vals else None,
            })

    write_csv(OUT / "page_switch_instances.csv", switch_instances)
    write_csv(OUT / "placement_lock_instances.csv", placement_instances)
    write_csv(OUT / "page_switch_summary_by_device.csv", ps_summary)
    write_csv(OUT / "chart_rebuild_cold_vs_warm.csv", rb_summary)
    write_csv(OUT / "chart_profiler_by_chart_type.csv", chart_rows)

    # Transposed PAGE_SWITCH_V082 table
    write_transposed_csv(
        OUT / "page_switch_summary_by_device_transposed.csv",
        [
            "Metryka",
            f"Quest 2 (n = {ps_lookup.get('Q2', {}).get('n_switches', 0)})",
            f"Quest 3 (n = {ps_lookup.get('Q3', {}).get('n_switches', 0)})",
        ],
        [
            ["Liczba przełączeń stron", *(ps_lookup.get(d, {}).get("n_switches", 0) for d in DEVICES)],
            ["Czas obsługi zdarzenia – średnia (mediana) [ms]", *(format_mean_median(ps_lookup.get(d, {}), "span_ms") for d in DEVICES)],
            ["Czas obsługi – min / max [ms]", *(format_min_max(ps_lookup.get(d, {}), "span_ms") for d in DEVICES)],
            ["Szczytowy czas klatki – średnia (mediana) [ms]", *(format_mean_median(ps_lookup.get(d, {}), "spike_ms") for d in DEVICES)],
            ["Szczytowy czas klatki – p95 [ms]", *(format_pl_number(ps_lookup.get(d, {}).get("p95_spike_ms")) for d in DEVICES)],
            ["Szczytowy czas klatki – min / max [ms]", *(format_min_max(ps_lookup.get(d, {}), "spike_ms") for d in DEVICES)],
            ["Udział przełączeń > 13,89 ms (budżet 72 Hz) [%]", *(format_pl_number(ps_lookup.get(d, {}).get("pct_over_13_89ms"), 1) for d in DEVICES)],
            ["Udział przełączeń > 27,78 ms (2 klatki) [%]", *(format_pl_number(ps_lookup.get(d, {}).get("pct_over_27_78ms"), 1) for d in DEVICES)],
            ["Przyrost sterty – średnia (mediana) [KB]", *(format_mean_median(ps_lookup.get(d, {}), "heap_kb", 1) for d in DEVICES)],
        ],
    )

    # Transposed Cold vs Warm REBUILD table
    rb_cases = [("Q2", "cold"), ("Q2", "warm"), ("Q3", "cold"), ("Q3", "warm")]
    rb_cols = [
        "Quest 2 – Pierwsze otwarcie (cold)",
        "Quest 2 – Ponowne otwarcie (warm)",
        "Quest 3 – Pierwsze otwarcie (cold)",
        "Quest 3 – Ponowne otwarcie (warm)",
    ]
    write_transposed_csv(
        OUT / "chart_rebuild_cold_vs_warm_transposed.csv",
        ["Metryka", *rb_cols],
        [
            ["Liczba przebudowań (REBUILD)", *(rb_lookup.get(c, {}).get("n_rebuilds", 0) for c in rb_cases)],
            ["Czas API XCharts – średnia (mediana) [ms]", *(format_mean_median(rb_lookup.get(c, {}), "api_ms") for c in rb_cases)],
            ["Czas API XCharts – min / max [ms]", *(format_min_max(rb_lookup.get(c, {}), "api_ms") for c in rb_cases)],
            ["Przyrost sterty – średnia (mediana) [KB]", *(format_mean_median(rb_lookup.get(c, {}), "heap_kb", 1) for c in rb_cases)],
            ["Maksymalny przyrost sterty [KB]", *(format_pl_number(rb_lookup.get(c, {}).get("max_heap_kb"), 1) for c in rb_cases)],
        ],
    )

    # Charts (600 DPI Times New Roman)
    write_bar_png(
        OUT / "page_switch_span_and_spike.png",
        "Przełączanie stron v0.8.2: czas obsługi i skok czasu klatki",
        [
            ("Q2\nCzas obsługi", ps_lookup.get("Q2", {}).get("median_span_ms"), "Q2"),
            ("Q3\nCzas obsługi", ps_lookup.get("Q3", {}).get("median_span_ms"), "Q3"),
            ("Q2\nSkok klatki\n(mediana)", ps_lookup.get("Q2", {}).get("median_spike_ms"), "Q2"),
            ("Q3\nSkok klatki\n(mediana)", ps_lookup.get("Q3", {}).get("median_spike_ms"), "Q3"),
            ("Q2\nSkok klatki\n(p95)", ps_lookup.get("Q2", {}).get("p95_spike_ms"), "Q2"),
            ("Q3\nSkok klatki\n(p95)", ps_lookup.get("Q3", {}).get("p95_spike_ms"), "Q3"),
        ],
        "Czas [ms]",
    )

    write_bar_png(
        OUT / "chart_rebuild_cold_vs_warm.png",
        "Przebudowa wykresu XCharts: pierwsze otwarcie (cold) vs ponowne (warm)",
        [
            ("Q2\nCold\n(pierwsze)", rb_lookup.get(("Q2", "cold"), {}).get("mean_api_ms"), "Q2"),
            ("Q3\nCold\n(pierwsze)", rb_lookup.get(("Q3", "cold"), {}).get("mean_api_ms"), "Q3"),
            ("Q2\nWarm\n(ponowne)", rb_lookup.get(("Q2", "warm"), {}).get("mean_api_ms"), "Q2"),
            ("Q3\nWarm\n(ponowne)", rb_lookup.get(("Q3", "warm"), {}).get("mean_api_ms"), "Q3"),
        ],
        "Średni czas API XCharts [ms]",
    )

    print(f"Page switch (v0.8.2): {len(switch_instances)} przełączeń, {len(rebuild_instances)} przebudowań do {OUT}")


if __name__ == "__main__":
    main()
