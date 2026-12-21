"""Shared, standard-library-only helpers for the metrics analyses."""

from __future__ import annotations

import csv
import binascii
import math
import re
import statistics
import struct
import unicodedata
import zlib
from collections import defaultdict
from pathlib import Path
from typing import Iterable

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator
except ImportError:
    plt = None
    MaxNLocator = None


METRICS_DIR = Path(__file__).resolve().parent
RESULTS_DIR = METRICS_DIR / "analysis_results"
DEVICES = ("Q2", "Q3")
COMMON_METRICS = (
    "average_frame_rate",
    "average_prediction_ms",
    "app_gpu_time_microseconds",
    "cpu_utilization_percentage",
    "gpu_utilization_percentage",
    "available_memory_MB",
    "app_pss_MB",
    "app_rss_MB",
    "app_uss_MB",
    "app_vss_MB",
    "app_gpu_physical_MB",
    "app_gpu_virtual_MB",
    "screen_tear_count",
    "early_frame_count",
    "stale_frame_count",
)

ALIASES = {
    "Time Stamp": "timestamp_ms",
    "average_prediction_milliseconds": "average_prediction_ms",
    "average_prediction_microseconds": "average_prediction_ms",
    "battery_temperature_celcius": "battery_temperature_celsius",
    "sensor_temperature_celcius": "sensor_temperature_celsius",
}

CHART_COLORS = {
    "Q2": (53, 105, 168),
    "Q3": (217, 119, 50),
    "live_chart": (53, 105, 168),
    "static_png": (217, 119, 50),
    "default": (79, 127, 114),
}
PNG_DPI = 600
RASTER_SCALE = 4


def canonical_column(name: str) -> str:
    clean = name.strip()
    return ALIASES.get(clean, clean)


def parse_number(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    try:
        number = float(value.strip())
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return number


def read_metric_csv(path: Path) -> list[dict]:
    """Read an OVR CSV and normalize event tags and shared column names.

    Q3 exports in this dataset have the event tag as an unheaded extra cell;
    Q2 exports have an explicit Event column. Both layouts are handled here.
    """
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        try:
            header = next(reader)
        except StopIteration:
            return []

        header = [item.strip() for item in header]
        canonical_header = [canonical_column(item) for item in header]
        try:
            timestamp_index = canonical_header.index("timestamp_ms")
        except ValueError:
            return []
        event_index = canonical_header.index("Event") if "Event" in canonical_header else None
        rows = []

        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            timestamp = parse_number(raw[timestamp_index] if timestamp_index < len(raw) else "")
            if timestamp is None:
                continue

            record = {"timestamp_ms": timestamp, "event_tags": []}
            for index, source_name in enumerate(header):
                if index >= len(raw):
                    break
                canonical = canonical_header[index]
                if canonical == "Event":
                    continue
                value = parse_number(raw[index])
                if canonical == "average_prediction_ms" and source_name == "average_prediction_microseconds" and value is not None:
                    value /= 1000.0
                if canonical == "timestamp_ms":
                    value = timestamp
                record[canonical] = value

            marker_text = ""
            if event_index is not None and event_index < len(raw):
                marker_text = raw[event_index]
            extras = raw[len(header):] if len(raw) > len(header) else []
            if extras:
                marker_text = "|".join(part for part in (marker_text, *extras) if part.strip())
            record["event_tags"] = [tag.strip().upper() for tag in marker_text.split("|") if tag.strip()]
            rows.append(record)
    return rows


def parse_event_directory(path: Path) -> dict | None:
    match = re.fullmatch(
        r"(?P<recording_id>test_\d+_\d+)_(?P<device>Q\d+)_(?P<band>5GHz|2_4GHz)_events",
        path.name,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    return {
        "recording_id": match.group("recording_id"),
        "device": match.group("device").upper(),
        "band": match.group("band"),
    }


def _event_name_and_sequence(path: Path) -> tuple[str, str] | None:
    match = re.fullmatch(r"(?P<event>.+)_(?P<sequence>\d{3})", path.stem)
    if not match:
        return None
    return match.group("event").upper(), match.group("sequence")


def _recording_number(recording_id: str) -> int:
    match = re.search(r"_(\d+)$", recording_id)
    return int(match.group(1)) if match else 0


def _source_prefix(recording_id: str) -> str:
    """Source folder prefix of a recording, e.g. test_2_3 -> test_2 (folder test_2_Q2)."""
    return recording_id.rsplit("_", 1)[0]


def _unity_exact_event_durations() -> dict[tuple[str, str, str], list[float]]:
    """Read exact event durations from the logger files paired with each recording."""
    recordings_by_device = defaultdict(set)
    for path in METRICS_DIR.rglob("test_*_*_*GHz_events"):
        meta = parse_event_directory(path)
        if meta:
            recordings_by_device[(_source_prefix(meta["recording_id"]), meta["device"])].add(meta["recording_id"])

    exact = {}
    for (source_prefix, device), recording_set in recordings_by_device.items():
        recording_list = sorted(recording_set, key=_recording_number)
        logs = sorted((METRICS_DIR / f"{source_prefix}_{device}").glob("WalcarkaEvents_*.csv"))
        # Test runs and their event logs are saved chronologically on each device.
        for recording_id, path in zip(recording_list, logs):
            with path.open("r", encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                open_starts = defaultdict(list)
                order = 0
                captured = defaultdict(list)
                for row in reader:
                    marker = (row.get("Event") or "").strip().upper()
                    match = re.fullmatch(r"([A-Z0-9_]+)_(START|STOP)", marker)
                    if not match:
                        continue
                    event_name, edge = match.groups()
                    timestamp = parse_number(row.get("ElapsedSinceLoggerStartMs"))
                    if timestamp is None:
                        continue
                    if edge == "START":
                        open_starts[event_name].append((timestamp, order))
                        order += 1
                    elif open_starts[event_name]:
                        start, start_order = open_starts[event_name].pop()
                        captured[event_name].append((start_order, timestamp - start))
            for event_name, intervals in captured.items():
                exact[(device, recording_id, event_name)] = [
                    duration for _, duration in sorted(intervals)
                ]
    return exact


def discover_event_instances(event_names: set[str] | None = None, band: str = "5GHz") -> list[dict]:
    """Return one row per extracted event capture across all source recordings.

    Recording names are used only to match paired files and preserve provenance.
    Result summaries pool captures by device and event.
    """
    instances = []
    for event_dir in sorted(METRICS_DIR.rglob("test_*_*_*GHz_events")):
        meta = parse_event_directory(event_dir)
        if not meta or meta["band"] != band:
            continue
        for path in sorted(event_dir.glob("*.csv")):
            parsed = _event_name_and_sequence(path)
            if not parsed:
                continue
            event_name, sequence = parsed
            if event_names and event_name not in event_names:
                continue

            rows = read_metric_csv(path)
            if not rows:
                continue
            start_tag = f"{event_name}_START"
            stop_tag = f"{event_name}_STOP"
            start_rows = [row for row in rows if start_tag in row["event_tags"]]
            stop_rows = [row for row in rows if stop_tag in row["event_tags"]]
            start_ms = start_rows[0]["timestamp_ms"] if start_rows else rows[0]["timestamp_ms"]
            stop_ms = stop_rows[-1]["timestamp_ms"] if stop_rows else rows[-1]["timestamp_ms"]
            if stop_ms < start_ms:
                start_ms, stop_ms = stop_ms, start_ms

            metric_rows = [
                row for row in rows
                if start_ms <= row["timestamp_ms"] <= stop_ms
                and any(row.get(metric) is not None for metric in COMMON_METRICS)
            ]
            means = {}
            for metric in COMMON_METRICS:
                values = [row[metric] for row in metric_rows if row.get(metric) is not None]
                means[metric] = statistics.fmean(values) if values else None

            instances.append({
                **meta,
                "event": event_name,
                "sequence": sequence,
                "source_file": str(path.relative_to(METRICS_DIR)),
                "start_ms": start_ms,
                "stop_ms": stop_ms,
                "duration_ms": stop_ms - start_ms,
                "duration_source": "extracted_event_timestamps",
                "metric_sample_count": len(metric_rows),
                "timing_note": "Duration uses Unity event timestamps when the companion log is available; OVR metric samples remain limited by their sampling interval.",
                **means,
            })

    exact_unity = _unity_exact_event_durations()
    by_recording_event = defaultdict(list)
    for instance in instances:
        by_recording_event[(instance["device"], instance["recording_id"], instance["event"])].append(instance)
    for (device, recording_id, event_name), group in by_recording_event.items():
        exact_durations = exact_unity.get((device, recording_id, event_name))
        if exact_durations and len(exact_durations) == len(group):
            for instance, duration in zip(sorted(group, key=lambda row: int(row["sequence"])), exact_durations):
                instance["duration_ms"] = duration
                instance["duration_source"] = "Unity ElapsedSinceLoggerStartMs"
    return instances


def discover_full_metric_files(band: str = "5GHz") -> list[dict]:
    """Find OVR files from all source recordings for the pooled baseline view."""
    files = []
    for device_dir in sorted(METRICS_DIR.glob("test_*_Q*")):
        if not device_dir.is_dir():
            continue
        device_match = re.fullmatch(r"test_\d+_(Q\d+)", device_dir.name, flags=re.IGNORECASE)
        if not device_match:
            continue
        device = device_match.group(1).upper()
        for path in sorted(device_dir.glob(f"test_*_{device}_{band}.csv")):
            match = re.match(r"(?P<recording_id>test_\d+_\d+)_", path.stem)
            if not match:
                continue
            files.append({"path": path, "device": device, "recording_id": match.group("recording_id")})
    return files


def aggregate_event_instances(instances: Iterable[dict], group_fields: tuple[str, ...] = ("device", "event")) -> list[dict]:
    groups = defaultdict(list)
    for row in instances:
        groups[tuple(row.get(field, "") for field in group_fields)].append(row)

    output = []
    for key, rows in sorted(groups.items(), key=lambda item: tuple(str(v) for v in item[0])):
        summary = {field: value for field, value in zip(group_fields, key)}
        summary["n_events"] = len(rows)
        for field in ("duration_ms", "metric_sample_count", *COMMON_METRICS):
            values = [row[field] for row in rows if row.get(field) is not None]
            summary[f"mean_{field}"] = statistics.fmean(values) if values else None
            summary[f"median_{field}"] = statistics.median(values) if values else None
            summary[f"stdev_{field}"] = statistics.stdev(values) if len(values) > 1 else 0.0 if values else None
            summary[f"min_{field}"] = min(values) if values else None
            summary[f"max_{field}"] = max(values) if values else None
        output.append(summary)
    return output


def aggregate_rows(rows: Iterable[dict], group_fields: tuple[str, ...], value_fields: tuple[str, ...]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row.get(field, "") for field in group_fields)].append(row)
    output = []
    for key, grouped in sorted(groups.items(), key=lambda item: tuple(str(v) for v in item[0])):
        summary = {field: value for field, value in zip(group_fields, key)}
        summary["n"] = len(grouped)
        for field in value_fields:
            values = [row[field] for row in grouped if row.get(field) is not None]
            summary[f"mean_{field}"] = statistics.fmean(values) if values else None
            summary[f"median_{field}"] = statistics.median(values) if values else None
            summary[f"stdev_{field}"] = statistics.stdev(values) if len(values) > 1 else 0.0 if values else None
        output.append(summary)
    return output


def write_csv(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = []
    seen = set()
    for row in rows:
        for field in row:
            if field not in seen:
                seen.add(field)
                fields.append(field)
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(value) for key, value in row.items()})


def write_transposed_csv(path: Path, headers: list[str], rows: Iterable[Iterable[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.writer(destination, delimiter=";", lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)


def format_pl_number(value, decimals: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:.{decimals}f}".replace(".", ",")


def format_mean_median(row: dict, metric: str, decimals: int = 2) -> str:
    mean = row.get(f"mean_{metric}")
    median = row.get(f"median_{metric}")
    if mean is None:
        return "—"
    return f"{format_pl_number(mean, decimals)} ({format_pl_number(median, decimals)})"


def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, (list, tuple, set)):
        return ";".join(str(item) for item in value)
    return value


def quantile(values: Iterable[float], percentile: float) -> float | None:
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return None
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


_FONT_3X5 = {
    "A": "25755", "B": "65656", "C": "34443", "D": "65556", "E": "74647",
    "F": "74644", "G": "34553", "H": "55755", "I": "72227", "J": "11152",
    "K": "55655", "L": "44447", "M": "57755", "N": "57775", "O": "25552",
    "P": "65644", "Q": "25573", "R": "65655", "S": "34216", "T": "72222",
    "U": "55557", "V": "55552", "W": "55775", "X": "55255", "Y": "55222",
    "Z": "71247", "0": "75557", "1": "26227", "2": "61247", "3": "61216",
    "4": "55711", "5": "74616", "6": "34652", "7": "71222", "8": "25252",
    "9": "25316", "-": "00700", "_": "00007", ".": "00002", ",": "00002",
    ":": "02020", "/": "11244", "(": "12221", ")": "42224", "%": "51245",
    "[": "64446", "]": "31113", "+": "02720", "?": "21202", " ": "00000",
}


def _ascii_text(value: str) -> str:
    value = value.replace("ł", "l").replace("Ł", "L").replace("µ", "u")
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


class _RasterCanvas:
    def __init__(self, width: int, height: int, background=(255, 255, 255)):
        self.scale = RASTER_SCALE
        self.width = width * self.scale
        self.height = height * self.scale
        self.pixels = bytearray(bytes(background) * (self.width * self.height))

    def _pixel_rect(self, x0, y0, x1, y1, color):
        x0, x1 = sorted((min(self.width, max(0, int(x0))), min(self.width, max(0, int(x1)))))
        y0, y1 = sorted((min(self.height, max(0, int(y0))), min(self.height, max(0, int(y1)))))
        if x1 <= x0 or y1 <= y0:
            return
        row_bytes = bytes(color) * (x1 - x0)
        for y in range(y0, y1):
            offset = (y * self.width + x0) * 3
            self.pixels[offset:offset + len(row_bytes)] = row_bytes

    def rect(self, x0, y0, x1, y1, color):
        self._pixel_rect(x0 * self.scale, y0 * self.scale,
                         x1 * self.scale, y1 * self.scale, color)

    def line(self, x0, y0, x1, y1, color, thickness=1):
        x0, y0, x1, y1 = (int(round(value * self.scale)) for value in (x0, y0, x1, y1))
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        error = dx - dy
        radius = max(0, thickness * self.scale // 2)
        while True:
            self._pixel_rect(x0 - radius, y0 - radius, x0 + radius + 1, y0 + radius + 1, color)
            if x0 == x1 and y0 == y1:
                break
            twice = 2 * error
            if twice > -dy:
                error -= dy
                x0 += sx
            if twice < dx:
                error += dx
                y0 += sy

    def text(self, x, y, value, color=(35, 40, 45), scale=1):
        clean = _ascii_text(str(value)).upper()
        pixel_scale = scale * self.scale
        cursor = int(round(x * self.scale))
        pixel_y = int(round(y * self.scale))
        for char in clean:
            pattern = _FONT_3X5.get(char, _FONT_3X5["?"])
            for row, digit in enumerate(pattern):
                bits = int(digit)
                for column in range(3):
                    if bits & (1 << (2 - column)):
                        self._pixel_rect(cursor + column * pixel_scale, pixel_y + row * pixel_scale,
                                         cursor + (column + 1) * pixel_scale,
                                         pixel_y + (row + 1) * pixel_scale, color)
            cursor += 4 * pixel_scale
        return (cursor - x * self.scale) / self.scale

    def centered_text(self, center_x, y, value, color=(35, 40, 45), scale=1):
        width = max(0, len(_ascii_text(str(value))) * 4 * scale - scale)
        self.text(center_x - width / 2, y, value, color, scale)

    def save_png(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = b"".join(
            b"\x00" + self.pixels[y * self.width * 3:(y + 1) * self.width * 3]
            for y in range(self.height)
        )

        def chunk(name: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + name + data + struct.pack(">I", binascii.crc32(name + data) & 0xFFFFFFFF)

        png = b"\x89PNG\r\n\x1a\n"
        png += chunk(b"IHDR", struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0))
        pixels_per_meter = round(PNG_DPI / 0.0254)
        png += chunk(b"pHYs", struct.pack(">IIB", pixels_per_meter, pixels_per_meter, 1))
        png += chunk(b"IDAT", zlib.compress(raw, 9))
        png += chunk(b"IEND", b"")
        path.write_bytes(png)


def _wrap_label(label: str, max_chars: int) -> list[str]:
    words = _ascii_text(label).upper().replace("_", " ").split()
    lines = []
    current = ""
    for word in words:
        pieces = [word[i:i + max_chars] for i in range(0, len(word), max_chars)] or [""]
        for piece in pieces:
            candidate = f"{current} {piece}".strip()
            if len(candidate) > max_chars and current:
                lines.append(current)
                current = piece
            else:
                current = candidate
    if current:
        lines.append(current)
    return lines


def _write_bar_png_bitmap(path: Path, title: str, items: list[tuple[str, float | None, str]], unit: str = "") -> None:
    usable = [(_chart_label(label), value, group) for label, value, group in items if value is not None]
    width, height = 1100, 680
    canvas = _RasterCanvas(width, height)
    if not usable:
        canvas.text(70, 100, "NO DATA", scale=3)
        canvas.save_png(path)
        return

    left, top, right, bottom = 105, 95, 35, 185
    plot_width, plot_height = width - left - right, height - top - bottom
    maximum = max((value for _, value, _ in usable), default=1.0)
    maximum = maximum * 1.15 if maximum > 0 else 1.0
    if unit:
        canvas.text(left, top - 25, unit, color=(80, 85, 90), scale=2)
    for tick in range(5):
        value = maximum * tick / 4
        y = top + plot_height - value / maximum * plot_height
        canvas.line(left, y, width - right, y, (225, 229, 233))
        tick_text = f"{value:.3g}"
        canvas.text(left - (len(tick_text) * 8 + 12), y - 5, tick_text, color=(90, 95, 100), scale=2)
    canvas.line(left, top, left, top + plot_height, (65, 70, 75), 2)
    canvas.line(left, top + plot_height, width - right, top + plot_height, (65, 70, 75), 2)

    slot = plot_width / len(usable)
    bar_width = min(92, int(slot * 0.60))
    for index, (label, value, group) in enumerate(usable):
        center = left + slot * (index + 0.5)
        bar_height = value / maximum * plot_height
        y = top + plot_height - bar_height
        color = CHART_COLORS.get(group, CHART_COLORS["default"])
        canvas.rect(center - bar_width / 2, y, center + bar_width / 2, top + plot_height, color)
        canvas.centered_text(center, max(top, y - 20), f"{value:.3g}", scale=2)
        label_lines = _wrap_label(label, max(8, int(slot / 4)))[:4]
        for line_index, line_text in enumerate(label_lines):
            canvas.centered_text(center, top + plot_height + 18 + line_index * 10, line_text,
                                 color=(55, 60, 65), scale=1)
    canvas.save_png(path)


def _write_line_png_bitmap(path: Path, title: str, traces: list[dict], y_label: str = "", x_label: str = "TIME FROM LOG START [MS]") -> None:
    traces = [dict(trace, label=_chart_label(trace["label"])) for trace in traces if trace.get("points")]
    width, height = 1200, 680
    canvas = _RasterCanvas(width, height)
    if not traces:
        canvas.text(70, 100, "NO DATA", scale=3)
        canvas.save_png(path)
        return

    left, top, right, bottom = 95, 90, 260, 100
    plot_width, plot_height = width - left - right, height - top - bottom
    xs = [x for trace in traces for x, _ in trace["points"]]
    ys = [y for trace in traces for _, y in trace["points"]]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmax == xmin:
        xmax += 1
    if ymax == ymin:
        ymax = ymin + 1
    padding = (ymax - ymin) * 0.08
    ymin, ymax = ymin - padding, ymax + padding
    if y_label:
        canvas.text(left, top - 25, y_label, color=(80, 85, 90), scale=2)
    for tick in range(5):
        value = ymin + (ymax - ymin) * tick / 4
        y = top + plot_height - (value - ymin) / (ymax - ymin) * plot_height
        canvas.line(left, y, width - right, y, (225, 229, 233))
        tick_text = f"{value:.3g}"
        canvas.text(left - (len(tick_text) * 8 + 12), y - 5, tick_text, color=(90, 95, 100), scale=2)
    canvas.line(left, top, left, top + plot_height, (65, 70, 75), 2)
    canvas.line(left, top + plot_height, width - right, top + plot_height, (65, 70, 75), 2)
    for tick in range(5):
        value = xmin + (xmax - xmin) * tick / 4
        x = left + (value - xmin) / (xmax - xmin) * plot_width
        canvas.line(x, top + plot_height, x, top + plot_height + 5, (65, 70, 75))
        tick_text = f"{value:.0f}"
        canvas.centered_text(x, top + plot_height + 12, tick_text, color=(90, 95, 100), scale=1)

    for trace in traces:
        color = CHART_COLORS.get(trace.get("group", ""), CHART_COLORS["default"])
        points = [
            (left + (x - xmin) / (xmax - xmin) * plot_width,
             top + plot_height - (y - ymin) / (ymax - ymin) * plot_height)
            for x, y in trace["points"]
        ]
        for first, second in zip(points, points[1:]):
            canvas.line(first[0], first[1], second[0], second[1], color, 2)

    legend_x, legend_y = width - right + 25, top
    for index, trace in enumerate(traces):
        y = legend_y + index * 22
        color = CHART_COLORS.get(trace.get("group", ""), CHART_COLORS["default"])
        canvas.line(legend_x, y + 3, legend_x + 20, y + 3, color, 3)
        for line_index, label_line in enumerate(_wrap_label(trace["label"], 24)[:2]):
            canvas.text(legend_x + 28, y - 1 + line_index * 9, label_line, color=(55, 60, 65), scale=1)
    canvas.centered_text(left + plot_width / 2, height - 23, x_label, color=(70, 75, 80), scale=2)
    canvas.save_png(path)


def _plot_style():
    return {
        "font.family": "serif",
        "font.serif": ["Times New Roman"],
        "font.size": 11,
        "font.weight": "bold",
        "axes.labelsize": 12,
        "axes.labelweight": "bold",
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
        "legend.fontsize": 10,
        "text.antialiased": True,
        "lines.antialiased": True,
        "savefig.dpi": PNG_DPI,
    }


def _chart_label(label: str) -> str:
    return re.sub(r"\bQ([23])\b", lambda match: f"Quest {match.group(1)}", str(label))


def _format_plot_value(value: float) -> str:
    if abs(value) >= 1000:
        return f"{value:,.0f}".replace(",", " ")
    if abs(value) >= 100:
        return f"{value:.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}".replace(".", ",")
    return f"{value:.2f}".replace(".", ",")


def write_bar_png(path: Path, title: str, items: list[tuple[str, float | None, str]], unit: str = "") -> None:
    if plt is None:
        return _write_bar_png_bitmap(path, title, items, unit)
    usable = [(label, value, group) for label, value, group in items if value is not None]
    path.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(_plot_style()):
        fig, ax = plt.subplots(figsize=(7.333, 4.533), dpi=PNG_DPI)
        if usable:
            labels = [_chart_label(label) for label, _, _ in usable]
            values = [value for _, value, _ in usable]
            colors = [tuple(channel / 255 for channel in CHART_COLORS.get(group, CHART_COLORS["default"])) for _, _, group in usable]
            bars = ax.bar(range(len(usable)), values, color=colors, width=0.66)
            ax.set_xticks(range(len(labels)), labels)
            multiline_labels = any("\n" in label for label in labels)
            rotation = 0 if multiline_labels or len(labels) <= 2 else 18
            ax.tick_params(axis="x", labelrotation=rotation)
            for label in ax.get_xticklabels():
                label.set_horizontalalignment("center" if rotation == 0 else "right")
                label.set_fontweight("bold")
            for label in ax.get_yticklabels():
                label.set_fontweight("bold")
            max_value = max(values) if values else 1
            ax.set_ylim(0, max_value * 1.18 if max_value > 0 else 1)
            for bar, value in zip(bars, values):
                ax.annotate(_format_plot_value(value), (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                            xytext=(0, 4), textcoords="offset points", ha="center", va="bottom",
                            fontsize=9, fontweight="bold")
            ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
        else:
            ax.text(0.5, 0.5, "No data", transform=ax.transAxes, ha="center", va="center")
        ax.set_ylabel(unit)
        ax.grid(axis="y", color="#d9dee4", linewidth=0.7)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        bottom = 0.28 if usable and any("\n" in label for label, _, _ in usable) else 0.18 if usable and len(usable) <= 2 else 0.32
        fig.subplots_adjust(left=0.12, right=0.98, top=0.97, bottom=max(bottom, 0.24))
        fig.tight_layout(pad=1.25)
        fig.savefig(path, dpi=PNG_DPI, facecolor="white", bbox_inches="tight", pad_inches=0.16)
        plt.close(fig)


def write_line_png(path: Path, title: str, traces: list[dict], y_label: str = "", x_label: str = "Czas od początku zapisu [ms]") -> None:
    if plt is None:
        return _write_line_png_bitmap(path, title, traces, y_label, x_label)
    traces = [trace for trace in traces if trace.get("points")]
    path.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(_plot_style()):
        fig, ax = plt.subplots(figsize=(8, 4.533), dpi=PNG_DPI)
        for trace in traces:
            color = tuple(channel / 255 for channel in CHART_COLORS.get(trace.get("group", ""), CHART_COLORS["default"]))
            points = sorted(trace["points"])
            ax.plot([point[0] for point in points], [point[1] for point in points],
                    label=_chart_label(trace["label"]), color=color, linewidth=1.5, marker="o", markersize=2)
        if traces:
            ax.legend(loc="best", frameon=True, prop={"weight": "bold", "size": 10})
            ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
        else:
            ax.text(0.5, 0.5, "No data", transform=ax.transAxes, ha="center", va="center")
        ax.set_xlabel(x_label, labelpad=12)
        ax.set_ylabel(y_label)
        for label in ax.get_xticklabels() + ax.get_yticklabels():
            label.set_fontweight("bold")
        ax.grid(True, color="#d9dee4", linewidth=0.7)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        fig.subplots_adjust(left=0.13, right=0.97, top=0.97, bottom=0.22)
        fig.tight_layout(pad=1.25)
        fig.savefig(path, dpi=PNG_DPI, facecolor="white", bbox_inches="tight", pad_inches=0.16)
        plt.close(fig)

