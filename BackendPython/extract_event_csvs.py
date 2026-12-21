import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path


MARKER_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_]*_(?:START|STOP))(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
MARKDOWN_SEPARATOR_RE = re.compile(r":?-{2,}:?")


def detect_encoding(path):
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            with path.open("r", encoding=encoding, newline="") as source:
                for _ in source:
                    pass
            return encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeError("Nie udalo sie rozpoznac kodowania pliku.")


def is_markdown_separator(cells):
    values = [cell.strip() for cell in cells if cell.strip()]
    return bool(values) and all(MARKDOWN_SEPARATOR_RE.fullmatch(value) for value in values)


def parse_row(line):
    stripped = line.strip()
    if not stripped or stripped.lower().startswith("sep="):
        return None

    if stripped.startswith("|"):
        body = stripped[1:]
        if body.endswith("|"):
            body = body[:-1]
        cells = next(csv.reader([body], delimiter="|", skipinitialspace=True))
        cells = [cell.strip() for cell in cells]
        if is_markdown_separator(cells):
            return None

        embedded_csv = max(cells, key=lambda cell: cell.count(","), default="")
        if embedded_csv.count(",") >= 2:
            row = next(csv.reader([embedded_csv], skipinitialspace=True))
        else:
            row = cells
    else:
        row = next(csv.reader([line], skipinitialspace=True))

    row = [cell.strip() for cell in row]
    return row if row and any(row) else None


def contains_marker(row):
    return bool(MARKER_RE.search(",".join(row)))


def looks_like_header(row):
    if contains_marker(row):
        return False
    first_value = next((cell for cell in row if cell.strip()), "")
    if not first_value:
        return False
    try:
        float(first_value)
        return False
    except ValueError:
        if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", first_value):
            return False
        return True


class EventFile:
    def __init__(self, event_name, sequence, output_dir, header, start_row):
        self.event_name = event_name
        self.sequence = sequence
        self.path = output_dir / f"{event_name}_{sequence:03d}.csv"
        self.file = self.path.open("x", encoding="utf-8", newline="")
        self.writer = csv.writer(self.file, lineterminator="\n")
        if header is not None:
            self.writer.writerow(header)
        self.writer.writerow(start_row)

    def write(self, row):
        self.writer.writerow(row)

    def close(self):
        self.file.close()


def choose_output_dir(input_path, requested_dir):
    if requested_dir is not None:
        output_dir = requested_dir
        if output_dir.exists() and any(output_dir.iterdir()):
            raise FileExistsError(
                f"Katalog wynikowy nie jest pusty: {output_dir}. "
                "Wybierz inny katalog, aby nie nadpisac wynikow."
            )
    else:
        base = input_path.with_name(f"{input_path.stem}_events")
        output_dir = base
        suffix = 2
        while output_dir.exists():
            output_dir = base.with_name(f"{base.name}_{suffix}")
            suffix += 1

    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def extract_events(input_path, output_dir, force_no_header=False):
    encoding = detect_encoding(input_path)
    header = None
    first_row_seen = False
    active = defaultdict(list)
    sequence_numbers = defaultdict(int)
    completed = []
    unmatched_stops = 0

    with input_path.open("r", encoding=encoding, newline="") as source:
        for line_number, line in enumerate(source, start=1):
            try:
                row = parse_row(line)
            except csv.Error as error:
                print(f"Pominieto niepoprawny wiersz {line_number}: {error}", file=sys.stderr)
                continue
            if row is None:
                continue

            if not first_row_seen:
                first_row_seen = True
                if not force_no_header and looks_like_header(row):
                    header = row
                    continue

            markers = [match.group(1).upper() for match in MARKER_RE.finditer(",".join(row))]

            for captures in active.values():
                for capture in captures:
                    capture.write(row)

            for marker in markers:
                if not marker.endswith("_START"):
                    continue
                event_name = marker[:-6]
                sequence_numbers[event_name] += 1
                capture = EventFile(
                    event_name,
                    sequence_numbers[event_name],
                    output_dir,
                    header,
                    row,
                )
                active[event_name].append(capture)

            for marker in markers:
                if not marker.endswith("_STOP"):
                    continue
                event_name = marker[:-5]
                if not active[event_name]:
                    unmatched_stops += 1
                    print(
                        f"Wiersz {line_number}: {marker} bez pasujacego START.",
                        file=sys.stderr,
                    )
                    continue
                capture = active[event_name].pop()
                capture.close()
                completed.append(capture.path)
                if not active[event_name]:
                    del active[event_name]

    incomplete = []
    for event_name, captures in list(active.items()):
        for capture in captures:
            capture.close()
            partial_path = capture.path.with_name(
                f"{capture.path.stem}_INCOMPLETE.csv"
            )
            capture.path.rename(partial_path)
            incomplete.append(partial_path)

    return completed, incomplete, unmatched_stops


def main():
    parser = argparse.ArgumentParser(
        description="Wytnij osobny CSV dla kazdej pary TAG_START / TAG_STOP."
    )
    parser.add_argument("input_csv", type=Path, help="Eksport CSV z markerami")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="Katalog wynikowy (domyslnie obok pliku jako <nazwa>_events)",
    )
    parser.add_argument(
        "--no-header",
        action="store_true",
        help="Nie wykrywaj automatycznie pierwszego wiersza jako naglowka",
    )
    args = parser.parse_args()

    if not args.input_csv.is_file():
        parser.error(f"Nie znaleziono pliku: {args.input_csv}")

    try:
        output_dir = choose_output_dir(args.input_csv, args.output_dir)
        completed, incomplete, unmatched_stops = extract_events(
            args.input_csv,
            output_dir,
            force_no_header=args.no_header,
        )
    except (OSError, UnicodeError, csv.Error) as error:
        parser.error(str(error))

    print(f"Zapisano {len(completed)} kompletnych zdarzen w: {output_dir}")
    if incomplete:
        print(f"Niekompletne zdarzenia do konca pliku: {len(incomplete)}")
    if unmatched_stops:
        print(f"Znaczniki STOP bez START: {unmatched_stops}")


if __name__ == "__main__":
    main()
