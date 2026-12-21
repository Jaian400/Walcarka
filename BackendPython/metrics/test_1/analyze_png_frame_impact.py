"""Join extracted PNG events with image timings and per-frame capture logs."""

from __future__ import annotations

import csv
import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

from analysis_common import (
    METRICS_DIR,
    RESULTS_DIR,
    _plot_style,
    discover_event_instances,
    format_pl_number,
    quantile,
    write_csv,
    write_transposed_csv,
)

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError:
    plt = None


OUT = RESULTS_DIR / "png"
EVENT_NAME = "PLOT_TEXTURE_DOWNLOAD"
FRAME_SAMPLE_PATTERN = re.compile(
    r"(?P<recording>test_\d+_\d+)_(?P<device>Q\d+)_(?P<band>5GHz|2_4GHz)_"
    r"image_transfer_frame_samples_.+\.csv$",
    re.IGNORECASE,
)
FRAME_BUDGET_MS = 1000.0 / 72.0
SLOW_FRAME_MS = 1000.0 / 36.0


def number(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def read_semicolon_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = []
        for raw in csv.DictReader(source, delimiter=";"):
            row = {}
            for key, value in raw.items():
                if key is None:
                    continue
                parsed = number(value)
                row[key.strip()] = parsed if parsed is not None else (value or "").strip()
            rows.append(row)
        return rows


def percentile(values: list[float], q: float) -> float | None:
    return quantile(values, q)


def distribution(prefix: str, values: list[float]) -> dict:
    return {
        f"{prefix}_n": len(values),
        f"{prefix}_mean_ms": statistics.fmean(values) if values else None,
        f"{prefix}_median_ms": statistics.median(values) if values else None,
        f"{prefix}_p95_ms": percentile(values, 0.95),
        f"{prefix}_p99_ms": percentile(values, 0.99),
        f"{prefix}_max_ms": max(values) if values else None,
        f"{prefix}_over_16_67ms": sum(value > 16.667 for value in values),
        f"{prefix}_over_27_78ms": sum(value > 27.778 for value in values),
        f"{prefix}_over_50ms": sum(value > 50.0 for value in values),
        f"{prefix}_over_100ms": sum(value > 100.0 for value in values),
    }


def event_sort_key(row: dict) -> tuple:
    return int(row.get("sequence", 0))


def extract_update_samples(rows: list[dict], batch_id: int, trial: int) -> list[dict]:
    selected = [row for row in rows if int(row.get("BatchId", -1)) == batch_id]
    selected.sort(key=lambda row: (float(row.get("UnityRealtimeMs", 0)), str(row.get("Phase", ""))))

    # Boundary rows repeat the preceding Update's deltaTime. Keep real Update samples only.
    by_frame: dict[int, dict] = {}
    priority = {"BEFORE": 0, "DURING": 1, "AFTER": 2}
    for row in selected:
        phase = row.get("Phase")
        if phase == "BOUNDARY":
            continue
        frame_value = number(row.get("Frame"))
        realtime = number(row.get("UnityRealtimeMs"))
        frame_time = number(row.get("FrameTime_ms"))
        elapsed = number(row.get("BatchElapsedMs"))
        if frame_value is None or realtime is None or frame_time is None or elapsed is None:
            continue
        frame = int(frame_value)
        candidate = {
            "trial": trial,
            "batch_id": batch_id,
            "phase": phase,
            "frame": frame,
            "unity_realtime_ms": realtime,
            "elapsed_from_download_start_ms": elapsed,
            "unity_frame_time_ms": frame_time,
            "unity_frame_fps": number(row.get("FrameFPS")),
        }
        existing = by_frame.get(frame)
        if existing is None or priority.get(phase, 0) > priority.get(existing["phase"], 0):
            by_frame[frame] = candidate

    samples = sorted(by_frame.values(), key=lambda row: row["unity_realtime_ms"])
    for index, sample in enumerate(samples):
        previous = samples[index - 1] if index else None
        sample["interval_from_previous_update_ms"] = (
            sample["unity_realtime_ms"] - previous["unity_realtime_ms"] if previous else None
        )
        sample["frame_time_delta_error_ms"] = (
            sample["unity_frame_time_ms"] - sample["interval_from_previous_update_ms"]
            if previous else None
        )
    return samples


def interval_phase(previous_elapsed: float | None, elapsed: float, stop_elapsed: float) -> str:
    if previous_elapsed is None:
        return "first_sample"
    if previous_elapsed < 0 and elapsed >= 0:
        return "crosses_download_start"
    if previous_elapsed < stop_elapsed <= elapsed:
        return "crosses_download_end"
    if elapsed < 0:
        return "before"
    if elapsed <= stop_elapsed:
        return "during"
    return "after"


def find_companion_file(recording: str, device: str, band: str, suffix: str) -> Path | None:
    wanted = f"{recording}_{device}_{band}_{suffix}"
    matches = sorted(METRICS_DIR.rglob(wanted))
    return matches[-1] if matches else None


def read_chart_windows(path: Path | None) -> list[dict]:
    if path is None:
        return []
    grouped = defaultdict(list)
    for row in read_semicolon_csv(path):
        timestamp = row.get("Timestamp")
        if not isinstance(timestamp, str) or not timestamp:
            continue
        try:
            parsed = dt.datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            continue
        grouped[parsed.replace(microsecond=0)].append((parsed, row))

    windows = []
    for second, entries in sorted(grouped.items()):
        entries.sort(key=lambda item: item[0])
        rows = [row for _, row in entries]
        numeric = lambda field: [row[field] for row in rows if isinstance(row.get(field), (int, float))]
        def mean(field: str) -> float | None:
            values = numeric(field)
            return statistics.fmean(values) if values else None
        windows.append({
            "window_timestamp": entries[-1][0],
            "window_source_timestamps": " | ".join(timestamp.strftime("%H:%M:%S.%f")[:-3] for timestamp, _ in entries),
            "n_chart_rows": len(rows),
            "n_metrics": len({row.get("Metric") for row in rows}),
            "window_frames_mean": mean("WindowFrames"),
            "points_added_across_charts": sum(numeric("PointsAdded")) if numeric("PointsAdded") else None,
            "chart_api_time_across_charts_ms": sum(numeric("ChartApiTime_ms")) if numeric("ChartApiTime_ms") else None,
            "chart_api_impact_across_charts_percent": sum(numeric("ChartApiImpact_Percent")) if numeric("ChartApiImpact_Percent") else None,
            "window_fps_mean": mean("WindowFPS"),
            "frame_time_mean_ms": mean("FrameTimeMean_ms"),
            "frame_time_p50_mean_ms": mean("FrameTimeP50_ms"),
            "frame_time_p95_mean_ms": mean("FrameTimeP95_ms"),
            "frame_time_p99_max_ms": max(numeric("FrameTimeP99_ms"), default=None),
        })
    return windows


def trial_rows_for_recording(frame_path: Path, events: list[dict], trial_offset: int) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict]]:
    match = FRAME_SAMPLE_PATTERN.fullmatch(frame_path.name)
    if not match:
        return [], [], [], [], []
    recording = match.group("recording")
    device = match.group("device").upper()
    band = match.group("band")
    event_trials = sorted(
        [row for row in events if row["recording_id"] == recording and row["device"] == device and row["event"] == EVENT_NAME],
        key=event_sort_key,
    )
    if not event_trials:
        return [], [], [{
            "device": device,
            "source_log": str(frame_path.relative_to(METRICS_DIR)),
            "frame_samples_file": str(frame_path.relative_to(METRICS_DIR)),
            "status": "brak wyciętych eventów PLOT_TEXTURE_DOWNLOAD",
        }]

    raw_frames = read_semicolon_csv(frame_path)
    batch_ids = sorted({int(row["BatchId"]) for row in raw_frames if isinstance(row.get("BatchId"), (int, float))})
    image_path = find_companion_file(recording, device, band, "image_transfer_results.csv")
    image_rows = read_semicolon_csv(image_path) if image_path else []
    profiler_path = find_companion_file(recording, device, band, "chart_profiler_results_v2.csv")
    profiler_windows = read_chart_windows(profiler_path)

    # image_transfer_results is append-only and stores the three image operations in call order.
    image_groups = [image_rows[index:index + 3] for index in range(0, len(image_rows), 3)]
    trial_records = []
    sample_records = []
    image_records = []
    chart_event_records = []
    quality_records = []
    if len(event_trials) != len(batch_ids):
        quality_records.append({
            "device": device,
            "source_log": str(frame_path.relative_to(METRICS_DIR)),
            "event_count": len(event_trials),
            "frame_batch_count": len(batch_ids),
            "image_profiler_rows": len(image_rows),
            "status": "liczba eventów różni się od liczby BatchId; parowanie chronologiczne wymaga kontroli",
        })
    if image_rows and len(image_rows) != len(event_trials) * 3:
        quality_records.append({
            "source_log": str(frame_path.relative_to(METRICS_DIR)),
            "device": device,
            "event_count": len(event_trials),
            "frame_batch_count": len(batch_ids),
            "image_profiler_rows": len(image_rows),
            "status": "oczekiwano 3 wierszy image_transfer_results na event; grupowanie jest chronologiczne",
        })

    n_trials = min(len(event_trials), len(batch_ids))
    for index in range(n_trials):
        trial_number = trial_offset + index + 1
        event = event_trials[index]
        batch_id = batch_ids[index]
        samples = extract_update_samples(raw_frames, batch_id, trial_number)
        start_rows = [row for row in raw_frames if int(row.get("BatchId", -1)) == batch_id and row.get("Marker") == "PLOT_TEXTURE_DOWNLOAD_START"]
        stop_rows = [row for row in raw_frames if int(row.get("BatchId", -1)) == batch_id and row.get("Marker") == "PLOT_TEXTURE_DOWNLOAD_STOP"]
        capture_duration = None
        if start_rows and stop_rows:
            capture_duration = number(stop_rows[-1].get("BatchElapsedMs"))
        if capture_duration is None:
            capture_duration = event.get("duration_ms")

        for sample in samples:
            sample["device"] = device
            sample["event_sequence"] = event["sequence"]
            sample["interval_phase"] = interval_phase(
                sample.get("elapsed_from_download_start_ms") - sample.get("interval_from_previous_update_ms")
                if sample.get("interval_from_previous_update_ms") is not None else None,
                sample["elapsed_from_download_start_ms"],
                capture_duration,
            )
            sample_records.append(sample)

        phases = defaultdict(list)
        for sample in samples:
            if sample.get("interval_from_previous_update_ms") is not None:
                phases[sample["interval_phase"]].append(sample["interval_from_previous_update_ms"])
        before_values = phases["before"]
        during_values = phases["during"]
        crossing_values = phases["crosses_download_end"]
        after_values = phases["after"]

        image_group = image_groups[index] if index < len(image_groups) else []
        image_total_times = [number(row.get("TotalTime_ms")) for row in image_group]
        image_total_times = [value for value in image_total_times if value is not None]
        image_fps = [number(row.get("AvgFPS")) for row in image_group]
        image_fps = [value for value in image_fps if value is not None]
        for image_row in image_group:
            image_records.append({
                "device": device,
                "trial": trial_number,
                "event_sequence": event["sequence"],
                "image_name": image_row.get("ImageName", ""),
                "total_time_ms": number(image_row.get("TotalTime_ms")),
                "frames_during_operation": number(image_row.get("FramesInBg")),
                "average_fps_during_operation": number(image_row.get("AvgFPS")),
                "managed_memory_delta_kb": number(image_row.get("AllocatedMemory_KB")),
                "measurement_note": "Czas obejmuje HTTP i LoadImage; FPS to średnia z całej operacji.",
            })
        first_after_sample = next((row for row in samples if row["interval_phase"] == "crosses_download_end"), None)

        linked_chart_window = None
        image_stop = None
        if image_group:
            try:
                image_stop = dt.datetime.strptime(
                    str(image_group[-1].get("Timestamp")), "%Y-%m-%d %H:%M:%S.%f"
                )
            except ValueError:
                image_stop = None
        if image_stop is not None:
            eligible = [window for window in profiler_windows if window["window_timestamp"] >= image_stop]
            if eligible:
                candidate = min(eligible, key=lambda window: window["window_timestamp"])
                lag_ms = (candidate["window_timestamp"] - image_stop).total_seconds() * 1000.0
                if lag_ms <= 1500.0:
                    linked_chart_window = candidate
                    chart_event_records.append({
                        "device": device,
                        "trial": trial_number,
                        "event_sequence": event["sequence"],
                        "image_group_end_local_time": image_stop.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                        "chart_window_timestamp": candidate["window_timestamp"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                        "chart_window_lag_after_image_group_ms": lag_ms,
                        "window_contains_all_three_chart_managers": candidate["n_chart_rows"] == 3 and candidate["n_metrics"] == 3,
                        "chart_api_time_across_charts_ms": candidate["chart_api_time_across_charts_ms"],
                        "points_added_across_charts": candidate["points_added_across_charts"],
                        "window_fps_mean": candidate["window_fps_mean"],
                        "frame_time_mean_ms": candidate["frame_time_mean_ms"],
                        "frame_time_p95_mean_ms": candidate["frame_time_p95_mean_ms"],
                        "frame_time_p99_max_ms": candidate["frame_time_p99_max_ms"],
                        "window_note": "Najbliższe okno po obrazach; obejmuje ok. 1 s i może wykraczać poza event. Przy 60–70 klatkach p99 jest bliskie maksimum okna.",
                    })

        trial_record = {
            "device": device,
            "band": band,
            "trial": trial_number,
            "event_sequence": event["sequence"],
            "source_event_file": event["source_file"],
            "event_duration_ms": event.get("duration_ms"),
            "frame_capture_duration_ms": capture_duration,
            "event_vs_frame_capture_delta_ms": (
                event["duration_ms"] - capture_duration
                if event.get("duration_ms") is not None and capture_duration is not None else None
            ),
            "ovr_metric_samples": event.get("metric_sample_count"),
            "ovr_average_fps": event.get("average_frame_rate"),
            "ovr_stale_frame_count": event.get("stale_frame_count"),
            "ovr_early_frame_count": event.get("early_frame_count"),
            "image_profiler_rows": len(image_group),
            "image_names": " | ".join(str(row.get("ImageName", "")) for row in image_group),
            "image_total_times_ms": " | ".join(str(round(value, 3)) for value in image_total_times),
            "image_mean_time_ms": statistics.fmean(image_total_times) if image_total_times else None,
            "image_min_time_ms": min(image_total_times) if image_total_times else None,
            "image_max_time_ms": max(image_total_times) if image_total_times else None,
            "image_avg_fps_mean": statistics.fmean(image_fps) if image_fps else None,
            "update_samples_before": len(before_values),
            "update_samples_during": len(during_values),
            "update_samples_crossing_event_end": len(crossing_values),
            "update_samples_after": len(after_values),
            "first_interval_crossing_event_end_ms": (
                first_after_sample.get("interval_from_previous_update_ms") if first_after_sample else None
            ),
            "first_logged_unity_frame_time_at_event_end_ms": (
                first_after_sample.get("unity_frame_time_ms") if first_after_sample else None
            ),
            "first_post_event_update_elapsed_ms": (
                first_after_sample.get("elapsed_from_download_start_ms") if first_after_sample else None
            ),
            "download_start_frame": start_rows[0].get("Frame") if start_rows else None,
            "download_stop_frame": stop_rows[-1].get("Frame") if stop_rows else None,
            "chart_profiler_window_timestamp": (
                linked_chart_window["window_timestamp"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                if linked_chart_window else None
            ),
            "chart_api_time_across_charts_ms": (
                linked_chart_window["chart_api_time_across_charts_ms"] if linked_chart_window else None
            ),
            "chart_window_fps": linked_chart_window["window_fps_mean"] if linked_chart_window else None,
            "chart_window_frame_time_p99_max_ms": (
                linked_chart_window["frame_time_p99_max_ms"] if linked_chart_window else None
            ),
            "pairing_method": "kolejność chronologiczna eventu, BatchId i trójek obrazów",
        }
        trial_record.update(distribution("before", before_values))
        trial_record.update(distribution("during", during_values))
        trial_record.update(distribution("crossing_event_end", crossing_values))
        trial_record.update(distribution("after", after_values))
        trial_records.append(trial_record)

    if image_path is None:
        quality_records.append({
            "device": device,
            "source_log": str(frame_path.relative_to(METRICS_DIR)),
            "event_count": len(event_trials),
            "frame_batch_count": len(batch_ids),
            "image_profiler_rows": 0,
            "status": "brak image_transfer_results.csv; czasy eventów i klatek nadal analizowane",
        })
    if profiler_path is None:
        quality_records.append({
            "device": device,
            "source_log": str(frame_path.relative_to(METRICS_DIR)),
            "event_count": len(event_trials),
            "frame_batch_count": len(batch_ids),
            "image_profiler_rows": len(image_rows),
            "status": "brak chart_profiler_results_v2.csv; profiler klatek działa niezależnie",
        })
    return trial_records, sample_records, quality_records, image_records, chart_event_records


def make_phase_summary(samples: list[dict]) -> list[dict]:
    phases = ("before", "during", "crosses_download_start", "crosses_download_end", "after")
    output = []
    for device in sorted({row["device"] for row in samples}):
        device_samples = [row for row in samples if row["device"] == device]
        for phase in phases:
            values = [
                row["interval_from_previous_update_ms"]
                for row in device_samples
                if row.get("interval_phase") == phase and row.get("interval_from_previous_update_ms") is not None
            ]
            record = {
                "device": device,
                "interval_phase": phase,
                "interpretation": {
                    "before": "klatka zakończyła się przed pobieraniem",
                    "during": "odstęp między Update mieści się w pobieraniu",
                    "crosses_download_start": "odstęp klatki przecina początek pobierania",
                    "crosses_download_end": "odstęp klatki przecina koniec pobierania; obejmuje czas bez Update",
                    "after": "odstęp klatki rozpoczął się po zakończeniu pobierania",
                }[phase],
            }
            record.update(distribution("frame_interval", values))
            logged_values = [
                row["unity_frame_time_ms"]
                for row in device_samples
                if row.get("interval_phase") == phase and row.get("unity_frame_time_ms") is not None
            ]
            record.update(distribution("logged_unity_frame_time", logged_values))
            output.append(record)
    return output


def make_overview(trials: list[dict], samples: list[dict], image_rows: list[dict]) -> list[dict]:
    rows = []
    for device in sorted({row["device"] for row in trials}):
        device_trials = [row for row in trials if row["device"] == device]
        device_samples = [row for row in samples if row["device"] == device]
        device_images = [row for row in image_rows if row["device"] == device]
        metrics = (
            ("Czas eventu pobrania PNG [ms]", [row["event_duration_ms"] for row in device_trials if row.get("event_duration_ms") is not None]),
            ("Czas capture klatek [ms]", [row["frame_capture_duration_ms"] for row in device_trials if row.get("frame_capture_duration_ms") is not None]),
            ("Odstęp przecinający koniec pobierania [ms]", [row["interval_from_previous_update_ms"] for row in device_samples if row.get("interval_phase") == "crosses_download_end" and row.get("interval_from_previous_update_ms") is not None]),
            ("Time.unscaledDeltaTime klatki przecinającej koniec [ms]", [row["unity_frame_time_ms"] for row in device_samples if row.get("interval_phase") == "crosses_download_end" and row.get("unity_frame_time_ms") is not None]),
        )
        for label, values in metrics:
            rows.append({
                "device": device,
                "metryka": label,
                "liczba": len(values),
                "średnia": statistics.fmean(values) if values else None,
                "mediana": statistics.median(values) if values else None,
                "minimum": min(values) if values else None,
                "maksimum": max(values) if values else None,
            })
        chart_fps = [row["chart_window_fps"] for row in device_trials if row.get("chart_window_fps") is not None]
        rows.append({
            "device": device,
            "metryka": "FPS z okna chart profilera po grupie PNG",
            "liczba": len(chart_fps),
            "średnia": statistics.fmean(chart_fps) if chart_fps else None,
            "mediana": statistics.median(chart_fps) if chart_fps else None,
            "minimum": min(chart_fps) if chart_fps else None,
            "maksimum": max(chart_fps) if chart_fps else None,
            "uwaga": "Okno ok. 1 s; obejmuje także czas poza eventem PNG.",
        })
        chart_api = [row["chart_api_time_across_charts_ms"] for row in device_trials if row.get("chart_api_time_across_charts_ms") is not None]
        rows.append({
            "device": device,
            "metryka": "Czas API XCharts w tym oknie [ms, suma 3 wykresów]",
            "liczba": len(chart_api),
            "średnia": statistics.fmean(chart_api) if chart_api else None,
            "mediana": statistics.median(chart_api) if chart_api else None,
            "minimum": min(chart_api) if chart_api else None,
            "maksimum": max(chart_api) if chart_api else None,
            "uwaga": "Oddzielny pomiar AddXAxisData/AddData; nie obejmuje dekodowania PNG ani renderowania GPU.",
        })
        names = sorted({str(row.get("image_name", "")) for row in device_images if row.get("image_name")})
        for name in names:
            values = [row["total_time_ms"] for row in device_images if row.get("image_name") == name and row.get("total_time_ms") is not None]
            fps_values = [row["average_fps_during_operation"] for row in device_images if row.get("image_name") == name and row.get("average_fps_during_operation") is not None]
            rows.append({
                "device": device,
                "metryka": f"Czas całej operacji {name} [ms]",
                "liczba": len(values),
                "średnia": statistics.fmean(values) if values else None,
                "mediana": statistics.median(values) if values else None,
                "minimum": min(values) if values else None,
                "maksimum": max(values) if values else None,
                "średni FPS podczas operacji": statistics.fmean(fps_values) if fps_values else None,
                "uwaga": "Łączny czas HTTP i dekodowania PNG; nie jest to sam czas transferu sieciowego.",
            })
        crossing = [row for row in device_samples if row.get("interval_phase") == "crosses_download_end"]
        rows.append({
            "device": device,
            "metryka": "Próby z odstępem klatek >100 ms na końcu eventu",
            "liczba": sum((row.get("interval_from_previous_update_ms") or 0) > 100 for row in crossing),
            "średnia": None,
            "mediana": None,
            "minimum": None,
            "maksimum": None,
            "uwaga": f"{len(device_trials)} prób z profilerem klatek; odstęp na granicy może obejmować końcówkę eventu.",
        })
    return rows


def write_timeline_png(path: Path, trial_rows: list[dict], samples: list[dict]) -> None:
    if plt is None or not trial_rows:
        return
    color_by_phase = {
        "before": "#3569a8",
        "during": "#4f7f72",
        "crosses_download_start": "#8c6bb1",
        "crosses_download_end": "#c43c39",
        "after": "#d97732",
    }
    phase_labels = {
        "before": "Przed pobieraniem",
        "during": "W trakcie eventu",
        "crosses_download_start": "Klatka przecina start",
        "crosses_download_end": "Klatka przecina koniec",
        "after": "Po pobieraniu",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(_plot_style()):
        fig, axes = plt.subplots(
            len(trial_rows), 1,
            figsize=(10.5, max(8.0, len(trial_rows) * 2.15)),
            dpi=600,
            sharex=False,
            squeeze=False,
        )
        axes = [row[0] for row in axes]
        for trial, ax in zip(trial_rows, axes):
            trial_samples = [row for row in samples if row["trial"] == trial["trial"]]
            duration = trial.get("frame_capture_duration_ms") or trial.get("event_duration_ms") or 0.0
            ax.axvspan(0, duration, color="#d9dee4", alpha=0.45, zorder=0)
            ax.axvline(0, color="#30343b", linewidth=0.9)
            ax.axvline(duration, color="#30343b", linewidth=1.1, linestyle="--")
            for phase, color in color_by_phase.items():
                points = [row for row in trial_samples if row.get("interval_phase") == phase and row.get("interval_from_previous_update_ms") is not None]
                if points:
                    ax.scatter(
                        [row["elapsed_from_download_start_ms"] for row in points],
                        [row["interval_from_previous_update_ms"] for row in points],
                        s=19,
                        color=color,
                        label=phase_labels[phase],
                        zorder=3,
                    )
            ax.axhline(FRAME_BUDGET_MS, color="#555555", linewidth=0.9, linestyle=":", label="Budżet 72 Hz: 13,89 ms")
            ax.axhline(SLOW_FRAME_MS, color="#a33a32", linewidth=0.9, linestyle="-.", label="36 Hz: 27,78 ms")
            ax.set_xlim(-1000, duration + 1000)
            max_y = max(
                [row["interval_from_previous_update_ms"] for row in trial_samples if row.get("interval_from_previous_update_ms") is not None]
                + [50.0]
            )
            ax.set_ylim(0, max(45.0, min(220.0, max_y * 1.12)))
            ax.set_ylabel("Odstęp klatek [ms]")
            ax.text(0.012, 0.92, f'{trial["device"]} · próba {trial["trial"]} · event {trial.get("event_duration_ms", 0):.1f} ms', transform=ax.transAxes, va="top", fontsize=9, fontweight="bold")
            ax.grid(True, color="#d9dee4", linewidth=0.65)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
        handles, labels = axes[0].get_legend_handles_labels()
        if handles:
            fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False, fontsize=9, bbox_to_anchor=(0.5, 0.995))
        axes[-1].set_xlabel("Czas względem początku pobierania [ms]", labelpad=10)
        fig.subplots_adjust(left=0.105, right=0.985, top=0.89, bottom=0.075, hspace=0.28)
        fig.savefig(path, dpi=600, facecolor="white", bbox_inches="tight", pad_inches=0.18)
        plt.close(fig)


def main() -> None:
    event_rows = discover_event_instances({EVENT_NAME})
    event_rows = [row for row in event_rows if row.get("band") == "5GHz"]
    frame_paths = sorted(
        path for path in METRICS_DIR.rglob("*_image_transfer_frame_samples_*.csv")
        if FRAME_SAMPLE_PATTERN.fullmatch(path.name)
    )

    trials = []
    samples = []
    image_records = []
    chart_event_records = []
    quality = []
    for frame_path in frame_paths:
        trial_rows, sample_rows, quality_rows, image_rows, chart_rows = trial_rows_for_recording(frame_path, event_rows, len(trials))
        trials.extend(trial_rows)
        samples.extend(sample_rows)
        image_records.extend(image_rows)
        chart_event_records.extend(chart_rows)
        quality.extend(quality_rows)

    duration_deltas = [
        abs(row["event_vs_frame_capture_delta_ms"])
        for row in trials
        if row.get("event_vs_frame_capture_delta_ms") is not None
    ]
    quality.append({
        "device_scope": "all devices and recordings pooled",
        "capture_files": len(frame_paths),
        "event_count": len(trials),
        "frame_batch_count": len(trials),
        "image_profiler_rows": len(image_records),
        "max_abs_event_frame_duration_delta_ms": max(duration_deltas) if duration_deltas else None,
        "status": (
            "całość połączona; czasy eventów i capture zgodne w granicach 0,1 ms"
            if trials and len(duration_deltas) == len(trials) and max(duration_deltas) <= 0.1
            else "całość połączona; sprawdź ewentualne braki lub różnice czasów"
        ),
    })

    phase_summary = make_phase_summary(samples)
    write_csv(OUT / "png_frame_impact_trials.csv", trials)
    write_csv(OUT / "png_frame_impact_samples.csv", samples)
    write_csv(OUT / "png_frame_impact_summary_by_phase.csv", phase_summary)
    q2_phases = {
        row["interval_phase"]: row
        for row in phase_summary
        if row.get("device") == "Q2"
    }
    phase_columns = (
        ("before", "Przed pobieraniem (before)"),
        ("during", "W trakcie pobierania (during)"),
        ("crosses_download_end", "Koniec pobierania / LoadImage (crosses_download_end)"),
        ("after", "Po pobieraniu (after)"),
    )
    write_transposed_csv(
        OUT / "png_frame_impact_summary_by_phase_transposed.csv",
        ["Metryka", *(label for _, label in phase_columns)],
        [
            ["Liczba klatek", *(q2_phases.get(phase, {}).get("frame_interval_n", 0) for phase, _ in phase_columns)],
            ["Średni odstęp klatek [ms]", *(format_pl_number(q2_phases.get(phase, {}).get("frame_interval_mean_ms")) for phase, _ in phase_columns)],
            ["Mediana odstępu klatek [ms]", *(format_pl_number(q2_phases.get(phase, {}).get("frame_interval_median_ms")) for phase, _ in phase_columns)],
            ["p95 odstępu klatek [ms]", *(format_pl_number(q2_phases.get(phase, {}).get("frame_interval_p95_ms")) for phase, _ in phase_columns)],
            ["Maksymalny odstęp klatek [ms]", *(format_pl_number(q2_phases.get(phase, {}).get("frame_interval_max_ms")) for phase, _ in phase_columns)],
            ["Klatki > 100 ms", *(q2_phases.get(phase, {}).get("frame_interval_over_100ms", 0) for phase, _ in phase_columns)],
        ],
    )
    write_csv(OUT / "png_frame_impact_overview.csv", make_overview(trials, samples, image_records))
    write_csv(OUT / "png_image_transfer_trials.csv", image_records)
    write_csv(OUT / "png_chart_profiler_event_windows.csv", chart_event_records)
    write_csv(OUT / "png_frame_impact_quality.csv", quality)
    write_timeline_png(OUT / "png_frame_time_around_download.png", trials, samples)

    print(
        f"PNG frame impact: {len(trials)} prób, {len(samples)} próbek klatek; "
        f"wyniki w {OUT}"
    )
    if quality:
        print(f"Kontrole jakości: {len(quality)} wpisów w png_frame_impact_quality.csv")


if __name__ == "__main__":
    main()
