"""Compare live TCP-stream windows with static PNG-download windows."""

from __future__ import annotations

import csv
import statistics
from pathlib import Path

from analysis_common import (
    COMMON_METRICS,
    METRICS_DIR,
    RESULTS_DIR,
    discover_event_instances,
    format_mean_median,
    format_pl_number,
    write_bar_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "live_vs_static"
METHOD_EVENTS = {
    "TCP_DATA_STREAM": "live_chart_proxy",
    "PLOT_TEXTURE_DOWNLOAD": "static_png_proxy",
}
PROFILER_FIELDS = {
    "chart_profiler_results.csv": ("PointsAdded", "ChartTime_ms", "FrameTime_ms", "ChartImpact_Percent", "FPS", "AllocatedMemory_B"),
    "chart_profiler_results_v2.csv": ("WindowFrames", "PointsAdded", "ChartApiTime_ms", "FrameTimeMean_ms", "FrameTimeP50_ms", "FrameTimeP95_ms", "FrameTimeP99_ms", "ChartApiImpact_Percent", "WindowFPS", "ManagedHeapDelta_KB"),
    "image_transfer_results.csv": ("TotalTime_ms", "FramesInBg", "AvgFPS", "AllocatedMemory_KB"),
}


def read_optional_profiler(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, delimiter=";")
        rows = []
        for row in reader:
            converted = {"source_file": str(path.relative_to(METRICS_DIR))}
            for key, value in row.items():
                if key is None:
                    continue
                try:
                    converted[key] = float(value.replace(",", ".")) if value else None
                except (ValueError, AttributeError):
                    converted[key] = value
            rows.append(converted)
        return rows


def main() -> None:
    raw_instances = discover_event_instances(set(METHOD_EVENTS))
    instances = []
    for event in raw_instances:
        fps = event.get("average_frame_rate")
        method = METHOD_EVENTS[event["event"]]
        instances.append({
            **event,
            "method": method,
            "frame_time_proxy_ms": 1000.0 / fps if fps and fps > 0 else None,
            "dataset_match_confirmed": "no dataset id/name is stored in the event CSV",
        })

    groups = {}
    for row in instances:
        groups.setdefault((row["device"], row["method"]), []).append(row)
    summary = []
    compare_metrics = (
        "duration_ms",
        "average_frame_rate",
        "frame_time_proxy_ms",
        "cpu_utilization_percentage",
        "gpu_utilization_percentage",
        "app_gpu_time_microseconds",
        "app_pss_MB",
        "app_rss_MB",
        "app_uss_MB",
    )
    for (device, method), rows in sorted(groups.items()):
        out = {
            "device": device,
            "method": method,
            "n_events": len(rows),
            "source_event": ";".join(sorted({row["event"] for row in rows})),
            "dataset_match_confirmed": "no",
        }
        for metric in compare_metrics:
            values = [row[metric] for row in rows if row.get(metric) is not None]
            out[f"mean_{metric}"] = statistics.fmean(values) if values else None
            out[f"median_{metric}"] = statistics.median(values) if values else None
        summary.append(out)

    profiler_rows = []
    profiler_status = []
    for filename, fields in PROFILER_FIELDS.items():
        paths = sorted(METRICS_DIR.rglob(filename))
        profiler_status.append({
            "file": filename,
            "available": bool(paths),
            "copies_found": len(paths),
            "needed_fields": ";".join(fields),
        })
        for path in paths:
            profiler_rows.extend(read_optional_profiler(path))

    profiler_summary = []
    if profiler_rows:
        for filename, fields in PROFILER_FIELDS.items():
            matching = [row for row in profiler_rows if row.get("source_file", "").endswith(filename)]
            if not matching:
                continue
            record = {"source_file": filename, "n_rows": len(matching)}
            for field in fields:
                values = [row[field] for row in matching if isinstance(row.get(field), (int, float))]
                record[f"mean_{field}"] = statistics.fmean(values) if values else None
                record[f"median_{field}"] = statistics.median(values) if values else None
            profiler_summary.append(record)

    write_csv(OUT / "live_vs_static_event_instances.csv", instances)
    write_csv(OUT / "live_vs_static_summary.csv", summary)
    grouped = {(row["device"], row["method"]): row for row in summary}
    table_cases = (
        ("Q2", "live_chart_proxy", "Quest 2 – TCP + XCharts (live_chart_proxy)"),
        ("Q2", "static_png_proxy", "Quest 2 – HTTP + PNG (static_png_proxy)"),
        ("Q3", "live_chart_proxy", "Quest 3 – TCP + XCharts (live_chart_proxy)"),
        ("Q3", "static_png_proxy", "Quest 3 – HTTP + PNG (static_png_proxy)"),
    )
    write_transposed_csv(
        OUT / "live_vs_static_summary_transposed.csv",
        ["Metryka", *(label for _, _, label in table_cases)],
        [
            ["Liczba eventów", *(grouped.get((device, method), {}).get("n_events", 0) for device, method, _ in table_cases)],
            ["Czas trwania – średnia (mediana) [ms]", *(format_mean_median(grouped.get((device, method), {}), "duration_ms") for device, method, _ in table_cases)],
            ["Średni FPS", *(format_pl_number(grouped.get((device, method), {}).get("mean_average_frame_rate")) for device, method, _ in table_cases)],
            ["Proxy czasu klatki [ms]", *(format_pl_number(grouped.get((device, method), {}).get("mean_frame_time_proxy_ms")) for device, method, _ in table_cases)],
            ["Wykorzystanie CPU [%]", *(format_pl_number(grouped.get((device, method), {}).get("mean_cpu_utilization_percentage")) for device, method, _ in table_cases)],
            ["Wykorzystanie GPU [%]", *(format_pl_number(grouped.get((device, method), {}).get("mean_gpu_utilization_percentage")) for device, method, _ in table_cases)],
            ["Czas GPU aplikacji [µs]", *(format_pl_number(grouped.get((device, method), {}).get("mean_app_gpu_time_microseconds"), 0) for device, method, _ in table_cases)],
            ["Pamięć PSS [MB]", *(format_pl_number(grouped.get((device, method), {}).get("mean_app_pss_MB")) for device, method, _ in table_cases)],
        ],
    )
    write_csv(OUT / "live_vs_static_profiler_status.csv", profiler_status)
    write_csv(OUT / "live_vs_static_profiler_summary.csv", profiler_summary)

    for metric, filename, title, unit in (
        ("mean_average_frame_rate", "live_vs_static_fps.png", "Średni FPS: strumień na żywo i PNG", "FPS"),
        ("mean_cpu_utilization_percentage", "live_vs_static_cpu.png", "Średnie użycie CPU: strumień na żywo i PNG", "Wykorzystanie CPU [%]"),
        ("mean_gpu_utilization_percentage", "live_vs_static_gpu.png", "Średnie użycie GPU: strumień na żywo i PNG", "Wykorzystanie GPU [%]"),
    ):
        method_labels = {
            "live_chart_proxy": "Wykres na żywo",
            "static_png_proxy": "Obraz PNG",
        }
        items = [
            (f'{row["device"]}\n{method_labels.get(row["method"], row["method"])}', row.get(metric), row["device"])
            for row in summary
        ]
        write_bar_png(OUT / filename, title, items, unit)

    print(f"Live vs PNG: zapisano {len(instances)} eventów do {OUT}")
    print("Wynik jest porównaniem proxy; potwierdzenie tego samego datasetu nie występuje w metrykach.")


if __name__ == "__main__":
    main()

