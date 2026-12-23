"""Interactive operations, panel placement, and XCharts cold/warm rebuild analysis for v0.9.2."""

from __future__ import annotations

import re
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


OUT = RESULTS_DIR / "interactions"
INTERACTION_TAGS = (
    "PANEL_ACCEPT_PREPARE",
    "PANEL_PLACEMENT_CONFIRM",
    "PAGE_SWITCH_V092",
    "DATASET_COMMIT_REBUILD",
    "MANUAL_PLACEMENT_CONFIRM",
    "QR_PLACEMENT_LOCK",
)
TAG_LABELS = {
    "PANEL_ACCEPT_PREPARE": "Akceptacja\npaneli",
    "PANEL_PLACEMENT_CONFIRM": "Zatwierdzenie\npanelu",
    "PAGE_SWITCH_V092": "Zmiana strony\nv0.9.2",
    "DATASET_COMMIT_REBUILD": "Commit\nbufora",
    "MANUAL_PLACEMENT_CONFIRM": "Manualne\nustawienie",
    "QR_PLACEMENT_LOCK": "Blokada\nQR",
}


def _parse_context(context: str) -> dict:
    parsed = {}
    for key, val in re.findall(r"(\w+)=([^,]+)", context or ""):
        try:
            parsed[key] = int(val)
        except ValueError:
            parsed[key] = val
    return parsed


def main() -> None:
    runs = discover_runs()
    all_batches = []
    commit_batches = []
    rebuild_instances = []

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]

        if run["frame_spike_path"]:
            grouped = defaultdict(list)
            for row in read_semicolon_csv(run["frame_spike_path"]):
                grouped[(int(row["BatchId"]), row["EventTag"], row["Context"])].append(row)

            for (bid, tag, ctx), rows in sorted(grouped.items()):
                if tag not in INTERACTION_TAGS:
                    continue
                span = float(rows[0]["SpanDuration_ms"])
                heap = float(rows[0]["ManagedHeapDelta_KB"])
                near_ft = [
                    float(r["FrameTime_ms"])
                    for r in rows
                    if r["Phase"] != "BOUNDARY"
                    and isinstance(r.get("BatchElapsedMs"), (int, float))
                    and -5.0 <= float(r["BatchElapsedMs"]) <= 100.0
                    and isinstance(r.get("FrameTime_ms"), (int, float))
                ]
                max_ft = max(near_ft) if near_ft else None
                rec = {
                    "device": device,
                    "run_id": run_id,
                    "batch_id": bid,
                    "event_tag": tag,
                    "context": ctx,
                    "span_duration_ms": span,
                    "managed_heap_delta_kb": heap,
                    "near_max_frame_time_ms": max_ft,
                    "exceeds_72hz_budget": (max_ft > 13.889) if max_ft is not None else False,
                    "exceeds_27_78ms": (max_ft > 27.778) if max_ft is not None else False,
                }
                all_batches.append(rec)
                if tag == "DATASET_COMMIT_REBUILD":
                    meta = _parse_context(ctx)
                    commit_batches.append({
                        **rec,
                        "samples": meta.get("samples"),
                        "active_charts": meta.get("activeCharts"),
                    })

        if run["chart_profiler_path"]:
            seen_charts = set()
            for row in read_semicolon_csv(run["chart_profiler_path"]):
                if row.get("RecordType") == "REBUILD":
                    chart = row.get("ChartObject", "")
                    kind = "cold" if chart not in seen_charts else "warm"
                    seen_charts.add(chart)
                    rebuild_instances.append({
                        "device": device,
                        "run_id": run_id,
                        "chart_object": chart,
                        "mode": row.get("Mode", ""),
                        "series_count": row.get("SeriesCount"),
                        "points_processed": row.get("PointsProcessed"),
                        "rebuild_kind": kind,
                        "api_time_ms": row.get("RebuildOrAppendApi_ms"),
                        "managed_heap_delta_kb": row.get("ManagedHeapDelta_KB"),
                    })

    # Summarize interactions by (device, event_tag)
    summary_rows = []
    lookup = {}
    for device in DEVICES:
        for tag in INTERACTION_TAGS:
            sub = [r for r in all_batches if r["device"] == device and r["event_tag"] == tag]
            if not sub:
                continue
            spans = [r["span_duration_ms"] for r in sub]
            spikes = [r["near_max_frame_time_ms"] for r in sub if r["near_max_frame_time_ms"] is not None]
            heaps = [r["managed_heap_delta_kb"] for r in sub]
            rec = {
                "device": device,
                "event_tag": tag,
                "n_events": len(sub),
                "mean_span_ms": statistics.fmean(spans),
                "median_span_ms": statistics.median(spans),
                "min_span_ms": min(spans),
                "max_span_ms": max(spans),
                "mean_spike_ms": statistics.fmean(spikes) if spikes else None,
                "median_spike_ms": statistics.median(spikes) if spikes else None,
                "p95_spike_ms": quantile(spikes, 0.95) if spikes else None,
                "min_spike_ms": min(spikes) if spikes else None,
                "max_spike_ms": max(spikes) if spikes else None,
                "pct_over_13_89ms": 100.0 * sum(r["exceeds_72hz_budget"] for r in sub) / len(sub),
                "pct_over_27_78ms": 100.0 * sum(r["exceeds_27_78ms"] for r in sub) / len(sub),
                "mean_heap_kb": statistics.fmean(heaps),
                "median_heap_kb": statistics.median(heaps),
            }
            summary_rows.append(rec)
            lookup[(device, tag)] = rec

    # Summarize DATASET_COMMIT_REBUILD by (device, active_charts, samples)
    commit_summary = []
    c_groups = defaultdict(list)
    for row in commit_batches:
        c_groups[(row["device"], row["active_charts"], row["samples"])].append(row)
    for (device, ac, samples), sub in sorted(c_groups.items()):
        spans = [r["span_duration_ms"] for r in sub]
        spikes = [r["near_max_frame_time_ms"] for r in sub if r["near_max_frame_time_ms"] is not None]
        commit_summary.append({
            "device": device,
            "active_charts": ac,
            "samples": samples,
            "n_commits": len(sub),
            "mean_span_ms": statistics.fmean(spans),
            "median_span_ms": statistics.median(spans),
            "mean_spike_ms": statistics.fmean(spikes) if spikes else None,
            "median_spike_ms": statistics.median(spikes) if spikes else None,
            "max_spike_ms": max(spikes) if spikes else None,
        })

    # Summarize Cold vs Warm REBUILD
    rb_summary = []
    rb_lookup = {}
    for device in DEVICES:
        for kind in ("cold", "warm"):
            sub = [r for r in rebuild_instances if r["device"] == device and r["rebuild_kind"] == kind]
            if not sub:
                continue
            apis = [r["api_time_ms"] for r in sub if isinstance(r.get("api_time_ms"), (int, float))]
            heaps = [r["managed_heap_delta_kb"] for r in sub if isinstance(r.get("managed_heap_delta_kb"), (int, float))]
            rec = {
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
            rb_summary.append(rec)
            rb_lookup[(device, kind)] = rec

    write_csv(OUT / "interactions_instances.csv", all_batches)
    write_csv(OUT / "interactions_summary.csv", summary_rows)
    write_csv(OUT / "dataset_commit_by_load.csv", commit_summary)
    write_csv(OUT / "chart_rebuild_cold_vs_warm.csv", rb_summary)

    # Thesis-friendly tall transposed interactions table
    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}
    write_transposed_csv(
        OUT / "interactions_summary_transposed.csv",
        [
            "Urządzenie – Operacja",
            "Liczba",
            "Czas obsługi – śr. (med.) [ms]",
            "Skok klatki – śr. (med.) [ms]",
            "p95 / max skoku [ms]",
            "Udział > 27,78 ms [%]",
        ],
        [
            [
                f"{dev_names[r['device']]} – {r['event_tag']}",
                r["n_events"],
                format_mean_median(r, "span_ms"),
                format_mean_median(r, "spike_ms"),
                f"{format_pl_number(r.get('p95_spike_ms'))} / {format_pl_number(r.get('max_spike_ms'))}",
                format_pl_number(r.get("pct_over_27_78ms"), 1),
            ]
            for r in summary_rows
        ],
    )

    write_transposed_csv(
        OUT / "dataset_commit_by_load_transposed.csv",
        [
            "Urządzenie – Wykresy / Próbki",
            "Liczba",
            "Czas obsługi – śr. (med.) [ms]",
            "Skok klatki – śr. (med.) [ms]",
            "Max skoku [ms]",
        ],
        [
            [
                f"{dev_names[r['device']]} – wykresy={r['active_charts']}, {r['samples']} próbek",
                r["n_commits"],
                format_mean_median(r, "span_ms"),
                format_mean_median(r, "spike_ms"),
                format_pl_number(r.get("max_spike_ms")),
            ]
            for r in commit_summary
        ],
    )

    rb_cases = [("Q2", "cold"), ("Q2", "warm"), ("Q3", "cold"), ("Q3", "warm")]
    write_transposed_csv(
        OUT / "chart_rebuild_cold_vs_warm_transposed.csv",
        [
            "Metryka",
            "Quest 2 – Pierwsze (cold)",
            "Quest 2 – Ponowne (warm)",
            "Quest 3 – Pierwsze (cold)",
            "Quest 3 – Ponowne (warm)",
        ],
        [
            ["Liczba przebudowań (REBUILD)", *(rb_lookup.get(c, {}).get("n_rebuilds", 0) for c in rb_cases)],
            ["Czas API XCharts – średnia (mediana) [ms]", *(format_mean_median(rb_lookup.get(c, {}), "api_ms") for c in rb_cases)],
            ["Czas API XCharts – min / max [ms]", *(format_min_max(rb_lookup.get(c, {}), "api_ms") for c in rb_cases)],
            ["Przyrost sterty – średnia (mediana) [KB]", *(format_mean_median(rb_lookup.get(c, {}), "heap_kb", 1) for c in rb_cases)],
        ],
    )

    # Chart: Median frame spike across 4 core v0.9.2 interactions
    chart_tags = ("PANEL_ACCEPT_PREPARE", "PANEL_PLACEMENT_CONFIRM", "PAGE_SWITCH_V092", "DATASET_COMMIT_REBUILD")
    items = [
        (f"{dev}\n{TAG_LABELS[tag]}", lookup.get((dev, tag), {}).get("median_spike_ms"), dev)
        for tag in chart_tags
        for dev in DEVICES
    ]
    write_bar_png(OUT / "interactions_spike_comparison.png", "Mediana skoku czasu klatki dla operacji w v0.9.2", items, "Mediana skoku czasu klatki [ms]")

    print(f"Interactions (v0.9.2): {len(all_batches)} zdarzeń, {len(rebuild_instances)} przebudowań do {OUT}")


if __name__ == "__main__":
    main()
