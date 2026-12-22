#!/usr/bin/env python3
"""Append Unity event-log markers to an OVR Metrics Tool CSV."""

import argparse
import csv
import re
from datetime import datetime, timezone
from pathlib import Path
from statistics import median


def read_csv(path):
    # utf-8-sig handles both plain UTF-8 and files written with a UTF-8 BOM.
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.reader(source))
    if not rows:
        raise ValueError(f"Plik jest pusty: {path}")
    return rows[0], rows[1:]


def find_column(header, name, path):
    try:
        return header.index(name)
    except ValueError as error:
        raise ValueError(f"Brak kolumny {name!r} w pliku {path}") from error


def parse_milliseconds(value, description):
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Niepoprawny czas {description}: {value!r}") from error


def calculate_offset_from_timestamps(ovr_path, events_path):
    """Estimate offset from OVR filename start time and Unity UTC event times."""
    match = re.search(r"(\d{8})_(\d{6})$", ovr_path.stem)
    if not match:
        raise ValueError(
            "Nie mogę odczytać czasu początku OVR z nazwy pliku. "
            "Podaj --offset-ms ręcznie. Oczekiwany koniec nazwy: RRRRMMDD_GGMMSS."
        )

    # OVR export names use the device's local time; interpret it in this
    # computer's local timezone, then compare in UTC with Unity's timestamps.
    ovr_start_local = datetime.strptime("_".join(match.groups()), "%Y%m%d_%H%M%S").astimezone()
    ovr_start_utc = ovr_start_local.astimezone(timezone.utc)

    header, rows = read_csv(events_path)
    elapsed_col = find_column(header, "ElapsedSinceLoggerStartMs", events_path)
    utc_col = find_column(header, "UtcTimestamp", events_path)
    offsets = []

    for row_number, row in enumerate(rows, start=2):
        if len(row) <= max(elapsed_col, utc_col) or not row[utc_col].strip():
            continue
        try:
            event_utc = datetime.fromisoformat(row[utc_col].strip().replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(
                f"Niepoprawny UtcTimestamp w wierszu {row_number} pliku {events_path}: "
                f"{row[utc_col]!r}"
            ) from error
        if event_utc.tzinfo is None:
            event_utc = event_utc.replace(tzinfo=timezone.utc)
        event_utc = event_utc.astimezone(timezone.utc)

        elapsed_ms = parse_milliseconds(
            row[elapsed_col], f"ElapsedSinceLoggerStartMs, wiersz {row_number}"
        )
        event_time_on_ovr_clock_ms = (event_utc - ovr_start_utc).total_seconds() * 1000.0
        offsets.append(event_time_on_ovr_clock_ms - elapsed_ms)

    if not offsets:
        raise ValueError(f"Brak poprawnych znaczników czasu w pliku {events_path}")

    return median(offsets), len(offsets), max(offsets) - min(offsets)


def merge_markers(ovr_path, events_path, output_path, offset_ms):
    ovr_header, ovr_rows = read_csv(ovr_path)
    event_header, event_rows = read_csv(events_path)

    timestamp_col = find_column(ovr_header, "Time Stamp", ovr_path)
    elapsed_col = find_column(event_header, "ElapsedSinceLoggerStartMs", events_path)
    event_col = find_column(event_header, "Event", events_path)
    frame_col = event_header.index("Frame") if "Frame" in event_header else None

    metric_width = len(ovr_header)
    if "Event" in ovr_header:
        marker_col = ovr_header.index("Event")
    else:
        marker_col = len(ovr_header)
        ovr_header.append("Event")
    if "UnityFrameAtEvent" in ovr_header:
        event_frame_col = ovr_header.index("UnityFrameAtEvent")
    else:
        event_frame_col = len(ovr_header)
        ovr_header.append("UnityFrameAtEvent")

    # Keep OVR metric rows unchanged. Write both event edges as separate rows
    # at their Unity elapsed times, mapped to the OVR timeline with one offset.
    entries = []
    for row_number, row in enumerate(ovr_rows):
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) < metric_width:
            row.extend([""] * (metric_width - len(row)))
        if len(row) <= timestamp_col:
            raise ValueError(f"Brak Time Stamp w wierszu {row_number + 2} pliku {ovr_path}")
        timestamp = parse_milliseconds(row[timestamp_col], f"Time Stamp, wiersz {row_number + 2}")
        if len(row) < len(ovr_header):
            row.extend([""] * (len(ovr_header) - len(row)))
        entries.append((timestamp, 1, row_number, row))

    if not entries:
        raise ValueError(f"Brak wierszy z metrykami w pliku {ovr_path}")

    markers_added = 0
    for row_number, event_row in enumerate(event_rows, start=2):
        if not event_row or len(event_row) <= event_col:
            continue
        marker = event_row[event_col].strip()
        if not marker:
            continue
        if marker.upper() in {"LOGGER_START", "LOGGER_STOP"}:
            continue
        edge = marker.upper().rsplit("_", 1)[-1]
        if edge not in {"START", "STOP"}:
            continue
        if len(event_row) <= elapsed_col:
            raise ValueError(f"Brak czasu zdarzenia w wierszu {row_number} pliku {events_path}")

        logger_elapsed = parse_milliseconds(
            event_row[elapsed_col], f"ElapsedSinceLoggerStartMs, wiersz {row_number}"
        )
        ovr_timestamp = logger_elapsed + offset_ms
        sparse = [""] * len(ovr_header)
        sparse[timestamp_col] = f"{ovr_timestamp:.3f}"
        sparse[marker_col] = marker
        if frame_col is not None and len(event_row) > frame_col:
            sparse[event_frame_col] = event_row[frame_col].strip()
        # START precedes a metric sample at the same time; STOP follows it.
        edge_order = 0 if edge == "START" else 2
        entries.append((ovr_timestamp, edge_order, row_number, sparse))
        markers_added += 1

    entries.sort(key=lambda entry: (entry[0], entry[1], entry[2]))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8-sig", newline="") as destination:
        writer = csv.writer(destination, lineterminator="\n")
        writer.writerow(ovr_header)
        writer.writerows(entry[3] for entry in entries)

    print(f"Zapisano plik z kolumną Event: {output_path}")
    print(f"Dodano {markers_added} znaczników operacji jako osobne wiersze.")
    print(f"Offset: OVR Time Stamp = czas loggera + {offset_ms:g} ms")


def main():
    parser = argparse.ArgumentParser(
        description="Dokleja znaczniki z logu Unity do CSV z OVR Metrics Tool."
    )
    parser.add_argument("ovr_csv", type=Path, help="CSV wyeksportowany z OVR Metrics Tool")
    parser.add_argument("events_csv", type=Path, help="WalcarkaEvents_*.csv z Unity")
    parser.add_argument(
        "-o", "--output", type=Path,
        help="Plik wynikowy (domyślnie obok CSV OVR z sufiksem _tagged)",
    )
    parser.add_argument(
        "--offset-ms", type=float,
        help=(
            "Ręczne przesunięcie zegarów. Jeśli pominięte, skrypt wyliczy je "
            "z czasu w nazwie OVR i UtcTimestamp w logu Unity."
        ),
    )
    args = parser.parse_args()

    for path in (args.ovr_csv, args.events_csv):
        if not path.is_file():
            parser.error(f"Nie znaleziono pliku: {path}")

    output_path = args.output or args.ovr_csv.with_name(
        f"{args.ovr_csv.stem}_tagged{args.ovr_csv.suffix}"
    )
    if output_path.resolve() in (args.ovr_csv.resolve(), args.events_csv.resolve()):
        parser.error("Plik wynikowy nie może nadpisać plików wejściowych.")

    try:
        if args.offset_ms is None:
            offset_ms, anchor_count, spread_ms = calculate_offset_from_timestamps(
                args.ovr_csv, args.events_csv
            )
            print(
                f"Automatyczny offset: {offset_ms:.3f} ms "
                f"(na podstawie {anchor_count} znaczników; rozrzut {spread_ms:.3f} ms)."
            )
        else:
            offset_ms = args.offset_ms
            print(f"Używam ręcznego offsetu: {offset_ms:.3f} ms.")
        merge_markers(args.ovr_csv, args.events_csv, output_path, offset_ms)
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
