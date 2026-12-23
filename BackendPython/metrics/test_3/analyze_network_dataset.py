"""Network protocol and dataset transfer analysis for v0.9.2."""

from __future__ import annotations

import statistics
from collections import defaultdict

from analysis_common import (
    DEVICES,
    RESULTS_DIR,
    discover_runs,
    format_mean_median,
    format_min_max,
    read_ovr_csv,
    write_bar_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "network_dataset"
TARGET_EVENTS = (
    "UDP_DISCOVERY",
    "TCP_CONNECT",
    "HTTP_GET_DATASETS",
    "TCP_DATASET_WIRE",
    "TCP_DATASET_TRANSFER",
    "DATASET_COMMIT_REBUILD",
)
EVENT_LABELS = {
    "UDP_DISCOVERY": "Wykrywanie\nUDP",
    "TCP_CONNECT": "Połączenie\nTCP",
    "HTTP_GET_DATASETS": "Lista\nHTTP",
    "TCP_DATASET_WIRE": "Transfer\nTCP (wire)",
    "TCP_DATASET_TRANSFER": "Transfer\nTCP",
    "DATASET_COMMIT_REBUILD": "Commit\nbufora",
}


def main() -> None:
    runs = discover_runs()
    event_instances = []

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]
        open_starts = defaultdict(list)
        for row in read_ovr_csv(run["ovr_path"]):
            ev = row.get("event", "")
            if not ev:
                continue
            if ev.endswith("_START"):
                name = ev[:-6]
                if name in TARGET_EVENTS:
                    open_starts[name].append(row["timestamp_ms"])
            elif ev.endswith("_STOP"):
                name = ev[:-5]
                if name in TARGET_EVENTS and open_starts[name]:
                    start_ms = open_starts[name].pop()
                    stop_ms = row["timestamp_ms"]
                    event_instances.append({
                        "device": device,
                        "run_id": run_id,
                        "event": name,
                        "start_ms": start_ms,
                        "stop_ms": stop_ms,
                        "duration_ms": stop_ms - start_ms,
                    })

    net_summary = []
    net_lookup = {}
    for device in DEVICES:
        for ev in TARGET_EVENTS:
            sub = [r for r in event_instances if r["device"] == device and r["event"] == ev]
            if not sub:
                continue
            durs = [r["duration_ms"] for r in sub]
            row = {
                "device": device,
                "event": ev,
                "n_events": len(sub),
                "mean_duration_ms": statistics.fmean(durs),
                "median_duration_ms": statistics.median(durs),
                "stdev_duration_ms": statistics.stdev(durs) if len(durs) > 1 else 0.0,
                "min_duration_ms": min(durs),
                "max_duration_ms": max(durs),
            }
            net_summary.append(row)
            net_lookup[(device, ev)] = row

    write_csv(OUT / "network_dataset_instances.csv", event_instances)
    write_csv(OUT / "network_dataset_summary_by_device.csv", net_summary)

    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}
    cases = [(d, e) for d in DEVICES for e in TARGET_EVENTS]
    write_transposed_csv(
        OUT / "network_dataset_summary_by_device_transposed.csv",
        [
            "Urządzenie – Zdarzenie",
            "Liczba zdarzeń",
            "Czas trwania – średnia (mediana) [ms]",
            "Czas trwania – min / max [ms]",
        ],
        [
            [
                f"{dev_names[d]} – {e}",
                net_lookup.get((d, e), {}).get("n_events", 0),
                format_mean_median(net_lookup.get((d, e), {}), "duration_ms"),
                format_min_max(net_lookup.get((d, e), {}), "duration_ms"),
            ]
            for d, e in cases
        ],
    )

    chart_events = ("UDP_DISCOVERY", "TCP_CONNECT", "HTTP_GET_DATASETS", "TCP_DATASET_TRANSFER")
    items = [
        (f"{dev}\n{EVENT_LABELS[ev]}", net_lookup.get((dev, ev), {}).get("median_duration_ms"), dev)
        for ev in chart_events
        for dev in DEVICES
    ]
    write_bar_png(OUT / "network_dataset_durations.png", "Mediana czasu operacji sieciowych i transferu zbioru (v0.9.2)", items, "Mediana czasu [ms]")

    print(f"Network/Dataset (v0.9.2): {len(event_instances)} zdarzeń sieciowych do {OUT}")


if __name__ == "__main__":
    main()
