"""Steady-state MR performance analysis for v0.8.2 (OVR 1 Hz + 72 Hz Unity windows)."""

from __future__ import annotations

import statistics
from collections import defaultdict

from analysis_common import (
    DEVICES,
    RESULTS_DIR,
    discover_runs,
    format_mean_median,
    format_pl_number,
    is_near_any,
    quantile,
    read_ovr_csv,
    read_semicolon_csv,
    scatter_elapsed_timestamps,
    write_bar_png,
    write_csv,
    write_line_png,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "steady_state"
OVR_METRICS = (
    "average_frame_rate",
    "average_prediction_ms",
    "cpu_utilization_percentage",
    "gpu_utilization_percentage",
    "app_gpu_time_microseconds",
    "timewarp_gpu_time_microseconds",
    "app_pss_MB",
    "available_memory_MB",
    "stale_frame_count",
)
UNITY_METRICS = (
    "WindowFPS",
    "FrameTimeMean_ms",
    "FrameTimeP50_ms",
    "FrameTimeP95_ms",
    "FrameTimeP99_ms",
    "FrameTimeMax_ms",
    "ManagedHeap_KB",
)

STATE_ORDER = ("CH1_LINE", "CH2_LINE", "SCATTER")
STATE_LABELS = {
    "CH1_LINE": "1 wykres (Line/Bar)",
    "CH2_LINE": "2 wykresy (Line/Bar)",
    "SCATTER": "Wykres punktowy (Scatter)",
}


def _ovr_to_unity_offset(ovr_rows: list[dict], cp_rows: list[dict]) -> float | None:
    """Align OVR timestamp_ms to Unity ElapsedMs using V082_VISIBLE_CHARTS_1_START vs first REBUILD."""
    ovr_start = next((r["timestamp_ms"] for r in ovr_rows if r.get("event") == "V082_VISIBLE_CHARTS_1_START"), None)
    unity_start = next(
        (float(r["ElapsedMs"]) for r in cp_rows if r.get("RecordType") == "REBUILD" and isinstance(r.get("ElapsedMs"), (int, float))),
        None,
    )
    if ovr_start is None or unity_start is None:
        return None
    return unity_start - ovr_start


def _summarize_group(rows: list[dict], fields: tuple[str, ...]) -> dict:
    summary = {"n_samples": len(rows)}
    for field in fields:
        vals = [r[field] for r in rows if r.get(field) is not None]
        summary[f"mean_{field}"] = statistics.fmean(vals) if vals else None
        summary[f"median_{field}"] = statistics.median(vals) if vals else None
        summary[f"stdev_{field}"] = statistics.stdev(vals) if len(vals) > 1 else (0.0 if vals else None)
        summary[f"min_{field}"] = min(vals) if vals else None
        summary[f"max_{field}"] = max(vals) if vals else None
    return summary


def main() -> None:
    runs = discover_runs()
    ovr_samples = []
    unity_windows = []
    per_run_rows = []
    pss_traces = []

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]
        ovr_rows = read_ovr_csv(run["ovr_path"])
        cp_rows = read_semicolon_csv(run["chart_profiler_path"]) if run["chart_profiler_path"] else []
        fw_rows = read_semicolon_csv(run["frame_window_path"]) if run["frame_window_path"] else []
        rel_elapsed = scatter_elapsed_timestamps(run["chart_profiler_path"])
        offset = _ovr_to_unity_offset(ovr_rows, cp_rows)

        # 1. Classify OVR 1 Hz rows by active state + Scatter proximity
        active = set()
        run_ovr_by_state = defaultdict(list)
        pss_points = []
        for row in ovr_rows:
            ev = row.get("event", "")
            if ev.endswith("_START"):
                active.add(ev[:-6])
            elif ev.endswith("_STOP"):
                active.discard(ev[:-5])
            if not row.get("has_ovr_metrics"):
                continue
            if row.get("app_pss_MB") is not None:
                pss_points.append((row["timestamp_ms"] / 1000.0, row["app_pss_MB"]))

            in_ch2 = "V082_VISIBLE_CHARTS_2" in active
            in_ch1 = "V082_VISIBLE_CHARTS_1" in active
            if not (in_ch1 or in_ch2):
                continue

            is_scatter = False
            if offset is not None and rel_elapsed:
                est_elapsed = row["timestamp_ms"] + offset
                is_scatter = is_near_any(est_elapsed, rel_elapsed, tolerance_ms=1200.0)

            state = "SCATTER" if is_scatter else ("CH2_LINE" if in_ch2 else "CH1_LINE")
            sample = {
                "device": device,
                "run_id": run_id,
                "state": state,
                "timestamp_ms": row["timestamp_ms"],
                **{metric: row.get(metric) for metric in OVR_METRICS},
            }
            fps = sample.get("average_frame_rate")
            sample["frame_time_proxy_ms"] = 1000.0 / fps if fps and fps > 0 else None
            ovr_samples.append(sample)
            run_ovr_by_state[state].append(sample)

        if run["run_number"] == 1 and pss_points:
            pss_traces.append({"label": f"{device} (seria 1)", "group": device, "points": pss_points})

        # 2. Classify Unity 72 Hz 1-second windows
        run_fw_by_state = defaultdict(list)
        for row in fw_rows:
            tag = row.get("StateTag", "")
            if tag not in ("STATION_PLACED_STATE|V082_VISIBLE_CHARTS_1", "STATION_PLACED_STATE|V082_VISIBLE_CHARTS_2"):
                continue
            elapsed = row.get("ElapsedMs")
            if not isinstance(elapsed, (int, float)):
                continue
            is_scatter = is_near_any(float(elapsed), rel_elapsed, tolerance_ms=1200.0)
            state = "SCATTER" if is_scatter else ("CH2_LINE" if tag.endswith("CHARTS_2") else "CH1_LINE")
            rec = {
                "device": device,
                "run_id": run_id,
                "state": state,
                "ElapsedMs": elapsed,
                "WindowFrames": row.get("WindowFrames"),
                **{metric: row.get(metric) for metric in UNITY_METRICS},
            }
            unity_windows.append(rec)
            run_fw_by_state[state].append(rec)

        for state in STATE_ORDER:
            fw_g = run_fw_by_state[state]
            ovr_g = run_ovr_by_state[state]
            if not fw_g and not ovr_g:
                continue
            per_run_rows.append({
                "device": device,
                "run_id": run_id,
                "state": state,
                "unity_windows_n": len(fw_g),
                "unity_frames_total": int(sum(r["WindowFrames"] for r in fw_g if r.get("WindowFrames"))),
                "unity_mean_fps": statistics.fmean(r["WindowFPS"] for r in fw_g) if fw_g else None,
                "unity_median_p95_ms": statistics.median(r["FrameTimeP95_ms"] for r in fw_g) if fw_g else None,
                "unity_median_p99_ms": statistics.median(r["FrameTimeP99_ms"] for r in fw_g) if fw_g else None,
                "ovr_samples_n": len(ovr_g),
                "ovr_mean_fps": statistics.fmean(r["average_frame_rate"] for r in ovr_g) if ovr_g else None,
                "ovr_mean_cpu_pct": statistics.fmean(r["cpu_utilization_percentage"] for r in ovr_g) if ovr_g else None,
                "ovr_mean_gpu_pct": statistics.fmean(r["gpu_utilization_percentage"] for r in ovr_g) if ovr_g else None,
                "ovr_mean_pss_mb": statistics.fmean(r["app_pss_MB"] for r in ovr_g) if ovr_g else None,
            })

    # Aggregate OVR by (device, state)
    ovr_summary = []
    ovr_lookup = {}
    for device in DEVICES:
        for state in STATE_ORDER:
            subset = [r for r in ovr_samples if r["device"] == device and r["state"] == state]
            if not subset:
                continue
            row = {"device": device, "state": state, **_summarize_group(subset, (*OVR_METRICS, "frame_time_proxy_ms"))}
            proxies = [r["frame_time_proxy_ms"] for r in subset if r.get("frame_time_proxy_ms") is not None]
            row["proxy_p50_ms"] = quantile(proxies, 0.50)
            row["proxy_p95_ms"] = quantile(proxies, 0.95)
            row["proxy_p99_ms"] = quantile(proxies, 0.99)
            row["stale_frame_sum"] = sum(r["stale_frame_count"] for r in subset if r.get("stale_frame_count") is not None)
            ovr_summary.append(row)
            ovr_lookup[(device, state)] = row

    # Aggregate Unity 72 Hz windows by (device, state)
    unity_summary = []
    unity_lookup = {}
    for device in DEVICES:
        for state in STATE_ORDER:
            subset = [r for r in unity_windows if r["device"] == device and r["state"] == state]
            if not subset:
                continue
            row = {
                "device": device,
                "state": state,
                "total_frames": int(sum(r["WindowFrames"] for r in subset if r.get("WindowFrames"))),
                **_summarize_group(subset, UNITY_METRICS),
            }
            unity_summary.append(row)
            unity_lookup[(device, state)] = row

    write_csv(OUT / "steady_state_per_run_summary.csv", per_run_rows)
    write_csv(OUT / "steady_state_ovr_summary.csv", ovr_summary)
    write_csv(OUT / "steady_state_unity_summary.csv", unity_summary)

    # Transposed OVR table
    cases = [(dev, st) for dev in DEVICES for st in STATE_ORDER]
    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}
    ovr_cols = [f"{dev_names[d]} – {STATE_LABELS[s]}" for d, s in cases]
    write_transposed_csv(
        OUT / "steady_state_ovr_summary_transposed.csv",
        ["Metryka", *ovr_cols],
        [
            ["Liczba próbek OVR [s]", *(ovr_lookup.get(c, {}).get("n_samples", 0) for c in cases)],
            ["Średni FPS (mediana)", *(format_mean_median(ovr_lookup.get(c, {}), "average_frame_rate") for c in cases)],
            ["Wykorzystanie CPU – średnia (mediana) [%]", *(format_mean_median(ovr_lookup.get(c, {}), "cpu_utilization_percentage") for c in cases)],
            ["Wykorzystanie GPU – średnia (mediana) [%]", *(format_mean_median(ovr_lookup.get(c, {}), "gpu_utilization_percentage") for c in cases)],
            ["Czas GPU aplikacji – średnia (mediana) [µs]", *(format_mean_median(ovr_lookup.get(c, {}), "app_gpu_time_microseconds", 0) for c in cases)],
            ["Czas TimeWarp GPU – średnia (mediana) [µs]", *(format_mean_median(ovr_lookup.get(c, {}), "timewarp_gpu_time_microseconds", 0) for c in cases)],
            ["Horyzont predykcji pozy – średnia (mediana) [ms]", *(format_mean_median(ovr_lookup.get(c, {}), "average_prediction_ms") for c in cases)],
            ["Pamięć PSS – średnia (mediana) [MB]", *(format_mean_median(ovr_lookup.get(c, {}), "app_pss_MB") for c in cases)],
            ["Dostępna pamięć – średnia (mediana) [MB]", *(format_mean_median(ovr_lookup.get(c, {}), "available_memory_MB") for c in cases)],
            ["Suma klatek przeterminowanych (stale)", *(int(ovr_lookup.get(c, {}).get("stale_frame_sum", 0)) for c in cases)],
        ],
    )

    # Transposed Unity 72 Hz table
    write_transposed_csv(
        OUT / "steady_state_unity_summary_transposed.csv",
        ["Metryka", *ovr_cols],
        [
            ["Liczba okien 1 s (łączna liczba klatek)", *(f"{unity_lookup.get(c, {}).get('n_samples', 0)} ({unity_lookup.get(c, {}).get('total_frames', 0)})" for c in cases)],
            ["FPS okna Unity – średnia (mediana)", *(format_mean_median(unity_lookup.get(c, {}), "WindowFPS") for c in cases)],
            ["Średni czas klatki – średnia (mediana) [ms]", *(format_mean_median(unity_lookup.get(c, {}), "FrameTimeMean_ms") for c in cases)],
            ["Mediana p50 czasu klatki [ms]", *(format_pl_number(unity_lookup.get(c, {}).get("median_FrameTimeP50_ms")) for c in cases)],
            ["Mediana p95 czasu klatki [ms]", *(format_pl_number(unity_lookup.get(c, {}).get("median_FrameTimeP95_ms")) for c in cases)],
            ["Mediana p99 czasu klatki [ms]", *(format_pl_number(unity_lookup.get(c, {}).get("median_FrameTimeP99_ms")) for c in cases)],
            ["Maksymalny czas klatki [ms]", *(format_pl_number(unity_lookup.get(c, {}).get("max_FrameTimeMax_ms")) for c in cases)],
            ["Sterta zarządzana – średnia (mediana) [KB]", *(format_mean_median(unity_lookup.get(c, {}), "ManagedHeap_KB", 0) for c in cases)],
        ],
    )

    # Charts (600 DPI Times New Roman)
    short_state = {"CH1_LINE": "1 wykres\n(Line/Bar)", "CH2_LINE": "2 wykresy\n(Line/Bar)", "SCATTER": "Wykres\nScatter"}
    fps_items = [
        (f"{dev}\n{short_state[st]}", unity_lookup.get((dev, st), {}).get("mean_WindowFPS"), dev)
        for st in STATE_ORDER
        for dev in DEVICES
    ]
    write_bar_png(OUT / "steady_state_fps_by_state.png", "Średni FPS (Unity 72 Hz) wg stanu stacji v0.8.2", fps_items, "FPS")

    ft_items = [
        (f"{dev}\n{label}", unity_lookup.get((dev, "CH2_LINE"), {}).get(field), dev)
        for label, field in (("p50", "median_FrameTimeP50_ms"), ("p95", "median_FrameTimeP95_ms"), ("p99", "median_FrameTimeP99_ms"))
        for dev in DEVICES
    ]
    write_bar_png(OUT / "steady_state_frame_time_p50_p95_p99.png", "Czas klatki Unity (2 wykresy Line/Bar): p50 / p95 / p99", ft_items, "Czas klatki [ms]")

    cpu_gpu_items = [
        (f"{dev}\nCPU", ovr_lookup.get((dev, "CH2_LINE"), {}).get("mean_cpu_utilization_percentage"), dev)
        for dev in DEVICES
    ] + [
        (f"{dev}\nGPU", ovr_lookup.get((dev, "CH2_LINE"), {}).get("mean_gpu_utilization_percentage"), dev)
        for dev in DEVICES
    ]
    write_bar_png(OUT / "steady_state_cpu_gpu_by_device.png", "Obciążenie CPU i GPU podczas wyświetlania 2 wykresów", cpu_gpu_items, "Wykorzystanie [%]")

    write_line_png(OUT / "steady_state_pss_over_time.png", "Zużycie pamięci PSS w czasie sesji (v0.8.2)", pss_traces, "Pamięć PSS [MB]", "Czas od początku zapisu [s]")

    print(f"Steady-state (v0.8.2): {len(ovr_samples)} próbek OVR, {len(unity_windows)} okien Unity do {OUT}")


if __name__ == "__main__":
    main()
