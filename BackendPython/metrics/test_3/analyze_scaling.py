"""0->4 concurrent chart scaling analysis for v0.9.2 (OVR 1 Hz + 72 Hz Unity windows)."""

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


OUT = RESULTS_DIR / "scaling"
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

STATE_ORDER = ("CH0", "CH1", "CH2", "CH3", "CH4", "CH4_SCATTER")
STATE_LABELS = {
    "CH0": "0 wykresów (StationRoot2)",
    "CH1": "1 wykres (Line/Bar)",
    "CH2": "2 wykresy (Line/Bar)",
    "CH3": "3 wykresy (Line/Bar)",
    "CH4": "4 wykresy (Line/Bar)",
    "CH4_SCATTER": "4 wykresy (+ Scatter)",
}


def _ovr_to_unity_offset(ovr_rows: list[dict], cp_rows: list[dict]) -> float | None:
    """Align OVR timestamp_ms to Unity ElapsedMs using first PANEL_ACCEPT_PREPARE_START vs first REBUILD."""
    ovr_start = next((r["timestamp_ms"] for r in ovr_rows if r.get("event") == "PANEL_ACCEPT_PREPARE_START"), None)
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

        # 1. Classify OVR 1 Hz rows by ACTIVE_CHARTS_0..4 + Scatter proximity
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

            active_ch = None
            for ch in ("4", "3", "2", "1", "0"):
                if f"ACTIVE_CHARTS_{ch}" in active:
                    active_ch = ch
                    break
            if active_ch is None:
                continue

            is_scatter = False
            if active_ch == "4" and offset is not None and rel_elapsed:
                is_scatter = is_near_any(row["timestamp_ms"] + offset, rel_elapsed, tolerance_ms=1200.0)

            state = "CH4_SCATTER" if is_scatter else f"CH{active_ch}"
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
            active_ch = None
            for ch in ("4", "3", "2", "1", "0"):
                if f"ACTIVE_CHARTS_{ch}" in tag:
                    active_ch = ch
                    break
            if active_ch is None:
                continue
            elapsed = row.get("ElapsedMs")
            if not isinstance(elapsed, (int, float)):
                continue
            is_scatter = (active_ch == "4") and is_near_any(float(elapsed), rel_elapsed, tolerance_ms=1200.0)
            state = "CH4_SCATTER" if is_scatter else f"CH{active_ch}"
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

    # Aggregate OVR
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

    # Aggregate Unity 72 Hz windows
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

    write_csv(OUT / "scaling_per_run_summary.csv", per_run_rows)
    write_csv(OUT / "scaling_ovr_summary.csv", ovr_summary)
    write_csv(OUT / "scaling_unity_summary.csv", unity_summary)

    # Thesis-friendly tall transposed OVR table (states as rows, metrics as columns)
    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}
    cases = [(d, s) for d in DEVICES for s in STATE_ORDER]
    write_transposed_csv(
        OUT / "scaling_ovr_summary_transposed.csv",
        [
            "Urządzenie – Stan",
            "Próbki OVR [s]",
            "FPS – śr. (med.)",
            "CPU – śr. (med.) [%]",
            "GPU – śr. (med.) [%]",
            "Czas GPU apl. – śr. [µs]",
            "TimeWarp – śr. [µs]",
            "Pamięć PSS – śr. [MB]",
            "Suma stale frames",
        ],
        [
            [
                f"{dev_names[d]} – {STATE_LABELS[s]}",
                ovr_lookup.get((d, s), {}).get("n_samples", 0),
                format_mean_median(ovr_lookup.get((d, s), {}), "average_frame_rate"),
                format_mean_median(ovr_lookup.get((d, s), {}), "cpu_utilization_percentage"),
                format_mean_median(ovr_lookup.get((d, s), {}), "gpu_utilization_percentage"),
                format_pl_number(ovr_lookup.get((d, s), {}).get("mean_app_gpu_time_microseconds"), 0),
                format_pl_number(ovr_lookup.get((d, s), {}).get("mean_timewarp_gpu_time_microseconds"), 0),
                format_pl_number(ovr_lookup.get((d, s), {}).get("mean_app_pss_MB")),
                int(ovr_lookup.get((d, s), {}).get("stale_frame_sum", 0)),
            ]
            for d, s in cases
        ],
    )

    # Thesis-friendly tall transposed Unity 72 Hz table
    write_transposed_csv(
        OUT / "scaling_unity_summary_transposed.csv",
        [
            "Urządzenie – Stan",
            "Okna 1 s (klatki)",
            "FPS Unity – śr. (med.)",
            "Czas klatki – śr. [ms]",
            "p50 / p95 / p99 [ms]",
            "Max [ms]",
            "Sterta – śr. [KB]",
        ],
        [
            [
                f"{dev_names[d]} – {STATE_LABELS[s]}",
                f"{unity_lookup.get((d, s), {}).get('n_samples', 0)} ({unity_lookup.get((d, s), {}).get('total_frames', 0)})",
                format_mean_median(unity_lookup.get((d, s), {}), "WindowFPS"),
                format_pl_number(unity_lookup.get((d, s), {}).get("mean_FrameTimeMean_ms")),
                " / ".join(
                    format_pl_number(unity_lookup.get((d, s), {}).get(f"median_FrameTimeP{p}_ms"))
                    for p in (50, 95, 99)
                ),
                format_pl_number(unity_lookup.get((d, s), {}).get("max_FrameTimeMax_ms")),
                format_pl_number(unity_lookup.get((d, s), {}).get("mean_ManagedHeap_KB"), 0),
            ]
            for d, s in cases
        ],
    )

    # Charts (600 DPI Times New Roman)
    short_labels = {
        "CH0": "0 wykr.",
        "CH1": "1 wykr.",
        "CH2": "2 wykr.",
        "CH3": "3 wykr.",
        "CH4": "4 wykr.",
        "CH4_SCATTER": "4 wykr.\n+Scatter",
    }
    fps_items = [
        (f"{dev}\n{short_labels[st]}", unity_lookup.get((dev, st), {}).get("mean_WindowFPS"), dev)
        for st in STATE_ORDER
        for dev in DEVICES
    ]
    write_bar_png(OUT / "scaling_fps_0_to_4.png", "Skalowanie FPS (Unity 72 Hz): 0–4 wykresy w v0.9.2", fps_items, "FPS")

    # CPU & GPU line chart across 0..4 Line/Bar charts
    cpu_gpu_traces = []
    for dev in DEVICES:
        cpu_pts = [(idx, ovr_lookup[(dev, f"CH{idx}")]["mean_cpu_utilization_percentage"]) for idx in range(5) if (dev, f"CH{idx}") in ovr_lookup]
        gpu_pts = [(idx, ovr_lookup[(dev, f"CH{idx}")]["mean_gpu_utilization_percentage"]) for idx in range(5) if (dev, f"CH{idx}") in ovr_lookup]
        cpu_gpu_traces.append({"label": f"{dev} – CPU [%]", "group": dev, "linestyle": "-", "points": cpu_pts})
        cpu_gpu_traces.append({"label": f"{dev} – GPU [%]", "group": dev, "linestyle": "--", "points": gpu_pts})
    write_line_png(OUT / "scaling_cpu_gpu_0_to_4.png", "Obciążenie CPU i GPU dla 0–4 wykresów Line/Bar (v0.9.2)", cpu_gpu_traces, "Wykorzystanie [%]", "Liczba aktywnych wykresów Line/Bar")

    ft_items = [
        (f"{dev}\n{label}", unity_lookup.get((dev, "CH4"), {}).get(field), dev)
        for label, field in (("p50", "median_FrameTimeP50_ms"), ("p95", "median_FrameTimeP95_ms"), ("p99", "median_FrameTimeP99_ms"))
        for dev in DEVICES
    ]
    write_bar_png(OUT / "scaling_frame_time_p50_p95_p99_ch4.png", "Czas klatki Unity (4 wykresy Line/Bar): p50 / p95 / p99", ft_items, "Czas klatki [ms]")

    write_line_png(OUT / "scaling_pss_over_time.png", "Zużycie pamięci PSS w czasie sesji (v0.9.2)", pss_traces, "Pamięć PSS [MB]", "Czas od początku zapisu [s]")

    print(f"Scaling (v0.9.2): {len(ovr_samples)} próbek OVR, {len(unity_windows)} okien Unity do {OUT}")


if __name__ == "__main__":
    main()
