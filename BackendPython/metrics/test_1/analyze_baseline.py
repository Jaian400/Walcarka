"""Pool unmarked baseline samples from all 5 GHz OVR recordings by device."""

from __future__ import annotations

import statistics
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from analysis_common import (
    RESULTS_DIR,
    discover_event_instances,
    discover_full_metric_files,
    format_mean_median,
    quantile,
    read_metric_csv,
    write_bar_png,
    write_csv,
    write_line_png,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "baseline"
STARTUP_WARMUP_MS = 5000.0
FRAME_METRICS = (
    "average_frame_rate",
    "average_prediction_ms",
    "cpu_utilization_percentage",
    "gpu_utilization_percentage",
    "app_gpu_time_microseconds",
    "available_memory_MB",
    "app_pss_MB",
    "app_rss_MB",
    "app_uss_MB",
)


def main() -> None:
    event_instances = discover_event_instances()
    event_windows = {}
    for event in event_instances:
        key = (event["device"], event["recording_id"])
        event_windows.setdefault(key, []).append((event["start_ms"], event["stop_ms"]))

    all_samples = []
    traces = {"average_frame_rate": [], "frame_time_proxy_ms": []}

    for source in discover_full_metric_files():
        meta = {key: source[key] for key in ("device", "recording_id")}
        rows = read_metric_csv(source["path"])
        if not rows:
            continue

        windows = event_windows.get((meta["device"], meta["recording_id"]), [])
        for row in rows:
            if not any(row.get(metric) is not None for metric in FRAME_METRICS):
                continue
            if row["timestamp_ms"] <= STARTUP_WARMUP_MS:
                continue
            inside_event = any(start <= row["timestamp_ms"] <= stop for start, stop in windows)
            if inside_event:
                continue
            sample = {
                **meta,
                "scope": "unmarked_time_candidate",
                "source_file": str(source["path"].relative_to(source["path"].parents[1])),
                "timestamp_ms": row["timestamp_ms"],
                **{metric: row.get(metric) for metric in FRAME_METRICS},
            }
            fps = sample.get("average_frame_rate")
            sample["frame_time_proxy_ms"] = 1000.0 / fps if fps and fps > 0 else None
            all_samples.append(sample)

    pooled_by_device = {}
    for device in ("Q2", "Q3"):
        pooled = [sample for sample in all_samples if sample["device"] == device]
        if not pooled:
            continue
        summary = {
            "device": device,
            "n_samples": len(pooled),
            "scope": f"all unmarked OVR samples pooled across recordings (timestamp_ms > {int(STARTUP_WARMUP_MS)} ms; startup excluded)",
            "summary_method": "sample-weighted statistics over all recordings",
        }
        for metric in FRAME_METRICS:
            values = [sample[metric] for sample in pooled if sample.get(metric) is not None]
            summary[f"mean_{metric}"] = statistics.fmean(values) if values else None
            summary[f"median_{metric}"] = statistics.median(values) if values else None
        proxy_values = [sample["frame_time_proxy_ms"] for sample in pooled if sample.get("frame_time_proxy_ms") is not None]
        summary["sampled_frame_time_proxy_p50_ms"] = quantile(proxy_values, 0.50)
        summary["sampled_frame_time_proxy_p95_ms"] = quantile(proxy_values, 0.95)
        summary["sampled_frame_time_proxy_p99_ms"] = quantile(proxy_values, 0.99)
        summary["frames_pxx_note"] = (
            f"Percentiles describe pooled 1-second OVR FPS samples (timestamp_ms > {int(STARTUP_WARMUP_MS)} ms, "
            "excluding app startup) converted to 1000/FPS, not individual frame times."
        )
        pooled_by_device[device] = summary
        for metric in ("average_frame_rate", "frame_time_proxy_ms"):
            device_samples = [sample for sample in pooled if sample.get(metric) is not None]
            traces[metric].append({
                "label": "Quest 2" if device == "Q2" else "Quest 3",
                "group": device,
                "points": [(index + 1, sample[metric]) for index, sample in enumerate(device_samples)],
            })

    by_device = list(pooled_by_device.values())

    write_csv(OUT / "baseline_unmarked_samples.csv", all_samples)
    write_csv(OUT / "baseline_summary_by_device.csv", by_device)
    devices = {row["device"]: row for row in by_device}
    time_proxy_row = []
    for device in ("Q2", "Q3"):
        summary = devices.get(device, {})
        time_proxy_row.append(" / ".join(
            "—" if summary.get(f"sampled_frame_time_proxy_p{percentile}_ms") is None
            else str(Decimal(str(summary[f"sampled_frame_time_proxy_p{percentile}_ms"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)).replace(".", ",")
            for percentile in (50, 95, 99)
        ))
    write_transposed_csv(
        OUT / "baseline_summary_by_device_transposed.csv",
        [
            "Metryka",
            f"Quest 2 (n = {devices.get('Q2', {}).get('n_samples', 0)})",
            f"Quest 3 (n = {devices.get('Q3', {}).get('n_samples', 0)})",
        ],
        [
            ["Liczba próbek", *(devices.get(device, {}).get("n_samples", 0) for device in ("Q2", "Q3"))],
            ["Średni FPS (mediana)", *(format_mean_median(devices.get(device, {}), "average_frame_rate") for device in ("Q2", "Q3"))],
            ["Proxy czasu klatki p50 / p95 / p99 [ms]", *time_proxy_row],
            ["Wykorzystanie CPU – średnia (mediana) [%]", *(format_mean_median(devices.get(device, {}), "cpu_utilization_percentage") for device in ("Q2", "Q3"))],
            ["Wykorzystanie GPU – średnia (mediana) [%]", *(format_mean_median(devices.get(device, {}), "gpu_utilization_percentage") for device in ("Q2", "Q3"))],
            ["Czas GPU aplikacji – średnia (mediana) [µs]", *(format_mean_median(devices.get(device, {}), "app_gpu_time_microseconds", 0) for device in ("Q2", "Q3"))],
            ["Pamięć PSS – średnia (mediana) [MB]", *(format_mean_median(devices.get(device, {}), "app_pss_MB") for device in ("Q2", "Q3"))],
            ["Dostępna pamięć – średnia (mediana) [MB]", *(format_mean_median(devices.get(device, {}), "available_memory_MB") for device in ("Q2", "Q3"))],
        ],
    )
    write_line_png(OUT / "baseline_fps_over_time.png", "FPS z połączonych zapisów", traces["average_frame_rate"], "Średni FPS z próbki OVR", "Numer próbki po połączeniu zapisów")
    write_line_png(OUT / "baseline_frame_time_proxy_over_time.png", "Proxy czasu klatki z połączonych zapisów", traces["frame_time_proxy_ms"], "1000 / FPS [ms]", "Numer próbki po połączeniu zapisów")
    write_bar_png(
        OUT / "baseline_mean_fps_by_device.png",
        "Średni FPS — próbki poza eventami ze wszystkich zapisów",
        [(row["device"], row.get("mean_average_frame_rate"), row["device"]) for row in by_device],
        "FPS",
    )
    proxy_percentile_items = [
        (f"{device}\np{percentile}", devices[device].get(f"sampled_frame_time_proxy_p{percentile}_ms"), device)
        for percentile in (50, 95, 99)
        for device in ("Q2", "Q3")
        if device in devices
    ]
    write_bar_png(
        OUT / "baseline_frame_time_proxy_p50_p95_p99.png",
        "Proxy czasu klatki p50 / p95 / p99",
        proxy_percentile_items,
        "1000 / FPS [ms]",
    )

    print(f"Baseline: połączono {len(all_samples)} próbek ze wszystkich zapisów do {OUT}")
    print(f"Zakres obejmuje wszystkie próbki poza wyciętymi eventami po rozruchu (timestamp_ms > {int(STARTUP_WARMUP_MS)} ms).")


if __name__ == "__main__":
    main()

