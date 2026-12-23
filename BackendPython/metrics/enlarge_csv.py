"""Enlarge a Walcarka CSV dataset N times with continuous timestamps and light random jitter.

Usage:
    python enlarge_csv.py <times>
    python enlarge_csv.py <times> --input path/to/file.csv --output path/to/out.csv
    python enlarge_csv.py path/to/file.csv <times>

Examples:
    python enlarge_csv.py 8
    python enlarge_csv.py 8 --jitter 0.03 --seed 42
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import random
import statistics
import sys
from pathlib import Path


DEFAULT_INPUT = (
    Path(__file__).resolve().parents[2]
    / "BackendService"
    / "static"
    / "WalcarkaDuo_2025_05_26_13_57.csv"
)


def _detect_delimiter(path: Path) -> str:
    first_line = path.open("r", encoding="utf-8-sig").readline()
    return ";" if first_line.count(";") > first_line.count(",") else ","


def _parse_walcarka_dt(row: list[str], date_idx: int, time_idx: int, ms_idx: int) -> dt.datetime:
    base = dt.datetime.strptime(f"{row[date_idx].strip()} {row[time_idx].strip()}", "%Y/%m/%d %H:%M:%S")
    ms = int(float(row[ms_idx].strip()))
    return base + dt.timedelta(milliseconds=ms)


def _format_walcarka_row(row: list[str], ms_idx: int | None, delimiter: str) -> str:
    """Match WalcarkaDuo CSV quoting: all fields double-quoted except Millisecond integer."""
    parts = []
    for idx, val in enumerate(row):
        if ms_idx is not None and idx == ms_idx:
            parts.append(str(val))
        else:
            escaped = str(val).replace('"', '""')
            parts.append(f'"{escaped}"')
    return delimiter.join(parts)


def _decimal_places(text: str) -> int:
    s = text.strip()
    if "." in s:
        return len(s.split(".", 1)[1])
    if "," in s:
        return len(s.split(",", 1)[1])
    return 0


def _jitter_value(text: str, rng: random.Random, rel_jitter: float) -> str:
    s = text.strip()
    if not s:
        return text
    uses_comma = "," in s and "." not in s
    try:
        val = float(s.replace(",", "."))
    except ValueError:
        return text

    decimals = _decimal_places(s)
    # Apply relative Gaussian-bounded jitter; small absolute floor for near-zero values
    scale = max(abs(val) * rel_jitter, 10 ** (-decimals) * 2 if decimals > 0 else 0.0)
    delta = rng.uniform(-scale, scale)
    new_val = val + delta

    if decimals > 0:
        formatted = f"{new_val:.{decimals}f}"
        return formatted.replace(".", ",") if uses_comma else formatted
    return str(int(round(new_val)))


def enlarge_csv(
    input_path: Path,
    times: int,
    output_path: Path | None = None,
    rel_jitter: float = 0.02,
    seed: int | None = None,
) -> Path:
    if times < 1:
        raise ValueError("times must be >= 1")
    if not input_path.exists():
        raise FileNotFoundError(f"Input CSV not found: {input_path}")

    delimiter = _detect_delimiter(input_path)
    with input_path.open("r", encoding="utf-8-sig", newline="") as src:
        rows = [row for row in csv.reader(src, delimiter=delimiter) if any(cell.strip() for cell in row)]

    if len(rows) < 2:
        raise ValueError("CSV must contain a header and at least one data row.")

    header = rows[0]
    data_rows = rows[1:]
    col_map = {name.strip(): idx for idx, name in enumerate(header)}
    has_walcarka_ts = all(k in col_map for k in ("Date", "Time", "Millisecond"))

    if output_path is None:
        output_path = Path(__file__).resolve().parent / f"{input_path.stem}_x{times}{input_path.suffix}"

    rng = random.Random(seed)
    out_rows: list[list[str]] = []

    if has_walcarka_ts:
        d_idx, t_idx, ms_idx = col_map["Date"], col_map["Time"], col_map["Millisecond"]
        ts_list = [_parse_walcarka_dt(r, d_idx, t_idx, ms_idx) for r in data_rows]
        deltas = [
            (b - a).total_seconds() * 1000.0
            for a, b in zip(ts_list, ts_list[1:])
            if (b - a).total_seconds() > 0
        ]
        step_ms = statistics.median(deltas) if deltas else 100.0
        # Precompute relative offsets from row 0 within a single copy
        rel_offsets_ms = [(ts - ts_list[0]).total_seconds() * 1000.0 for ts in ts_list]
        copy_span_ms = rel_offsets_ms[-1] + step_ms

        for copy_idx in range(times):
            base_dt = ts_list[0] + dt.timedelta(milliseconds=copy_idx * copy_span_ms)
            for row_idx, orig_row in enumerate(data_rows):
                new_row = list(orig_row)
                if copy_idx > 0:
                    jittered_dt = base_dt + dt.timedelta(milliseconds=rel_offsets_ms[row_idx])
                    new_row[d_idx] = jittered_dt.strftime("%Y/%m/%d")
                    new_row[t_idx] = jittered_dt.strftime("%H:%M:%S")
                    new_row[ms_idx] = str(jittered_dt.microsecond // 1000)
                    for col_idx in range(len(new_row)):
                        if col_idx in (d_idx, t_idx, ms_idx):
                            continue
                        new_row[col_idx] = _jitter_value(new_row[col_idx], rng, rel_jitter)
                out_rows.append(new_row)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8", newline="\n") as dst:
            dst.write(_format_walcarka_row(header, None, delimiter) + "\n")
            for row in out_rows:
                dst.write(_format_walcarka_row(row, ms_idx, delimiter) + "\n")
    else:
        # Generic CSV fallback: keep copy 0 exact, jitter all numeric columns in copies 1..times-1
        for copy_idx in range(times):
            for orig_row in data_rows:
                if copy_idx == 0:
                    out_rows.append(list(orig_row))
                else:
                    out_rows.append([_jitter_value(cell, rng, rel_jitter) for cell in orig_row])

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8", newline="") as dst:
            writer = csv.writer(dst, delimiter=delimiter, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(out_rows)

    print(
        f"Created {output_path} | {len(data_rows)} -> {len(out_rows)} rows "
        f"({times}x, jitter=+/-{rel_jitter * 100:.1f}%)"
    )
    return output_path


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Enlarge a CSV dataset N times with continuous timestamps and light random jitter.")
    parser.add_argument("arg1", help="Multiplier (times, e.g. 8) OR path to input CSV")
    parser.add_argument("arg2", nargs="?", help="Multiplier (times) if arg1 is a CSV path")
    parser.add_argument("-i", "--input", type=Path, default=None, help=f"Input CSV path (default: {DEFAULT_INPUT.name})")
    parser.add_argument("-o", "--output", type=Path, default=None, help="Output CSV path")
    parser.add_argument("-j", "--jitter", type=float, default=0.02, help="Relative random jitter (default: 0.02 = +/-2%%)")
    parser.add_argument("-s", "--seed", type=int, default=None, help="Optional RNG seed for reproducibility")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.arg2 is not None:
        input_path = Path(args.arg1)
        times = int(args.arg2)
    else:
        times = int(args.arg1)
        input_path = args.input if args.input is not None else DEFAULT_INPUT
    enlarge_csv(input_path, times, output_path=args.output, rel_jitter=args.jitter, seed=args.seed)


if __name__ == "__main__":
    main()
