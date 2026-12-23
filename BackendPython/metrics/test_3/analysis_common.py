"""Shared helpers for test_3 (v0.9.2 configurable MR panels) performance analysis."""

from __future__ import annotations

import csv
import math
import re
from decimal import Decimal, ROUND_HALF_UP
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
TEST2_RESULTS_DIR = METRICS_DIR.parent / "test_2" / "analysis_results"
DEVICES = ("Q2", "Q3")
PNG_DPI = 600

CHART_COLORS = {
    "Q2": (53, 105, 168),
    "Q3": (217, 119, 50),
    "v082": (53, 105, 168),
    "v092": (217, 119, 50),
    "default": (79, 127, 114),
}

ALIASES = {
    "Time Stamp": "timestamp_ms",
    "average_prediction_milliseconds": "average_prediction_ms",
    "average_prediction_microseconds": "average_prediction_ms",
    "battery_temperature_celcius": "battery_temperature_celsius",
    "sensor_temperature_celcius": "sensor_temperature_celsius",
}


def canonical_column(name: str) -> str:
    clean = name.strip()
    return ALIASES.get(clean, clean)


def parse_number(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def read_ovr_csv(path: Path) -> list[dict]:
    """Read merged OVR + Unity event CSV (test_3_{k}_{dev}.csv)."""
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        try:
            header = [item.strip() for item in next(reader)]
        except StopIteration:
            return []
        canonical_header = [canonical_column(item) for item in header]
        ts_idx = canonical_header.index("timestamp_ms")
        ev_idx = canonical_header.index("Event") if "Event" in canonical_header else None
        frame_idx = canonical_header.index("UnityFrameAtEvent") if "UnityFrameAtEvent" in canonical_header else None

        rows = []
        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            ts = parse_number(raw[ts_idx] if ts_idx < len(raw) else "")
            if ts is None:
                continue
            record: dict = {"timestamp_ms": ts, "event": "", "unity_frame": None, "has_ovr_metrics": False}
            for idx, src_name in enumerate(header):
                if idx >= len(raw):
                    break
                canon = canonical_header[idx]
                if canon in ("Event", "UnityFrameAtEvent", "timestamp_ms"):
                    continue
                val = parse_number(raw[idx])
                if canon == "average_prediction_ms" and src_name == "average_prediction_microseconds" and val is not None:
                    val /= 1000.0
                record[canon] = val
            if record.get("average_frame_rate") is not None:
                record["has_ovr_metrics"] = True
            if ev_idx is not None and ev_idx < len(raw):
                record["event"] = raw[ev_idx].strip().upper()
            if frame_idx is not None and frame_idx < len(raw):
                record["unity_frame"] = parse_number(raw[frame_idx])
            rows.append(record)
    return rows


def read_semicolon_csv(path: Path) -> list[dict]:
    """Read semicolon-delimited Unity profiler CSV."""
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = []
        for raw in csv.DictReader(source, delimiter=";"):
            row = {}
            for key, value in raw.items():
                if key is None:
                    continue
                clean_key = key.strip()
                text = (value or "").strip()
                if clean_key in ("UtcTimestamp", "StateTag", "EventTag", "Context", "Phase", "Marker", "RecordType", "ChartObject", "Mode", "PrimaryMetric"):
                    row[clean_key] = text
                else:
                    num = parse_number(text)
                    row[clean_key] = num if num is not None else text
            rows.append(row)
        return rows


def read_comma_csv(path: Path) -> list[dict]:
    """Read comma-delimited summary CSV (with numeric coercion)."""
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = []
        for raw in csv.DictReader(source):
            row = {}
            for key, value in raw.items():
                if key is None:
                    continue
                clean_key = key.strip()
                text = (value or "").strip()
                num = parse_number(text)
                row[clean_key] = num if num is not None else text
            rows.append(row)
        return rows


def discover_runs() -> list[dict]:
    """Discover all paired Q2 and Q3 runs in test_3/Q2 and test_3/Q3."""
    runs = []
    for device in DEVICES:
        dev_dir = METRICS_DIR / device
        if not dev_dir.is_dir():
            continue
        for ovr_path in sorted(dev_dir.glob(f"test_3_*_{device}.csv")):
            match = re.fullmatch(rf"(test_3_(\d+)_{device})\.csv", ovr_path.name)
            if not match:
                continue
            prefix = match.group(1)
            run_num = int(match.group(2))
            fw_matches = sorted(dev_dir.glob(f"{prefix}_frame_window_stats_*.csv"))
            fs_matches = sorted(dev_dir.glob(f"{prefix}_frame_spike_samples_*.csv"))
            cp_matches = sorted(dev_dir.glob(f"{prefix}_chart_profiler_mr_*.csv"))
            ev_dir = dev_dir / f"{prefix}_events"
            runs.append({
                "device": device,
                "run_id": prefix,
                "run_number": run_num,
                "ovr_path": ovr_path,
                "frame_window_path": fw_matches[-1] if fw_matches else None,
                "frame_spike_path": fs_matches[-1] if fs_matches else None,
                "chart_profiler_path": cp_matches[-1] if cp_matches else None,
                "events_dir": ev_dir if ev_dir.is_dir() else None,
            })
    return runs


def scatter_elapsed_timestamps(chart_profiler_path: Path | None) -> list[float]:
    if chart_profiler_path is None or not chart_profiler_path.exists():
        return []
    return [
        float(row["ElapsedMs"])
        for row in read_semicolon_csv(chart_profiler_path)
        if row.get("ChartObject") == "ChartRelationships" and isinstance(row.get("ElapsedMs"), (int, float))
    ]


def is_near_any(value: float, targets: list[float], tolerance_ms: float = 1200.0) -> bool:
    return any(abs(value - target) <= tolerance_ms for target in targets)


def quantile(values: Iterable[float], percentile: float) -> float | None:
    ordered = sorted(v for v in values if v is not None)
    if not ordered:
        return None
    pos = (len(ordered) - 1) * percentile
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def format_pl_number(value, decimals: int = 2) -> str:
    if value is None or value == "":
        return "—"
    quant = Decimal("1") if decimals == 0 else Decimal("1." + "0" * decimals)
    rounded = Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP)
    return str(rounded).replace(".", ",")


def format_mean_median(row: dict, metric: str, decimals: int = 2) -> str:
    mean = row.get(f"mean_{metric}")
    median = row.get(f"median_{metric}")
    if mean is None or mean == "":
        return "—"
    return f"{format_pl_number(mean, decimals)} ({format_pl_number(median, decimals)})"


def format_min_max(row: dict, metric: str, decimals: int = 2) -> str:
    lo = row.get(f"min_{metric}")
    hi = row.get(f"max_{metric}")
    if lo is None or hi is None or lo == "" or hi == "":
        return "—"
    return f"{format_pl_number(lo, decimals)} / {format_pl_number(hi, decimals)}"


def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, (list, tuple, set)):
        return ";".join(str(item) for item in value)
    return value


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


def write_transposed_csv(path: Path, headers: list[str], rows: Iterable[Iterable]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.writer(destination, delimiter=";", lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)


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
        raise RuntimeError("matplotlib is required for 600 DPI Times New Roman charts; run with BackendPython\\.venv\\Scripts\\python.exe")
    usable = [(label, value, group) for label, value, group in items if value is not None]
    path.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(_plot_style()):
        fig_width = max(7.333, len(usable) * 1.18) if len(usable) > 6 else 7.333
        fig, ax = plt.subplots(figsize=(fig_width, 4.533), dpi=PNG_DPI)
        if usable:
            labels = [_chart_label(label) for label, _, _ in usable]
            values = [value for _, value, _ in usable]
            colors = [tuple(c / 255 for c in CHART_COLORS.get(group, CHART_COLORS["default"])) for _, _, group in usable]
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
                ax.annotate(
                    _format_plot_value(value),
                    (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                    xytext=(0, 4),
                    textcoords="offset points",
                    ha="center",
                    va="bottom",
                    fontsize=9,
                    fontweight="bold",
                )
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


def write_line_png(path: Path, title: str, traces: list[dict], y_label: str = "", x_label: str = "Czas od początku zapisu [s]") -> None:
    if plt is None:
        raise RuntimeError("matplotlib is required for 600 DPI Times New Roman charts; run with BackendPython\\.venv\\Scripts\\python.exe")
    traces = [trace for trace in traces if trace.get("points")]
    path.parent.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(_plot_style()):
        fig, ax = plt.subplots(figsize=(8, 4.533), dpi=PNG_DPI)
        for trace in traces:
            color = tuple(c / 255 for c in CHART_COLORS.get(trace.get("group", ""), CHART_COLORS["default"]))
            linestyle = trace.get("linestyle", "-")
            points = sorted(trace["points"])
            ax.plot(
                [pt[0] for pt in points],
                [pt[1] for pt in points],
                label=_chart_label(trace["label"]),
                color=color,
                linewidth=1.8,
                linestyle=linestyle,
                marker="o",
                markersize=4 if len(points) <= 12 else 2,
            )
        if traces:
            ax.legend(loc="best", frameon=True, prop={"weight": "bold", "size": 10})
            ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
            if all(len(t["points"]) <= 6 for t in traces):
                xs = sorted({pt[0] for t in traces for pt in t["points"]})
                ax.set_xticks(xs)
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
