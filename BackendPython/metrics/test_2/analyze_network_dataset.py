"""Network protocol, dataset transfer, and commit-rebuild analysis for v0.8.2."""

from __future__ import annotations

import re
import statistics
from collections import defaultdict

from analysis_common import (
    DEVICES,
    RESULTS_DIR,
    discover_runs,
    format_mean_median,
    format_min_max,
    read_ovr_csv,
    read_semicolon_csv,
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


def _parse_context(context: str) -> dict:
    parsed = {}
    for key, val in re.findall(r"(\w+)=([^,]+)", context or ""):
        try:
            parsed[key] = int(val)
        except ValueError:
            parsed[key] = val
    return parsed


def main() -> None:
    runs = discover_runs()
    event_instances = []
    commit_instances = []

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]

        # 1. Extract exact durations from START/STOP event markers in merged OVR CSV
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

        # 2. Extract DATASET_COMMIT_REBUILD details by sample count & active charts
        if run["frame_spike_path"]:
            batches = defaultdict(list)
            for row in read_semicolon_csv(run["frame_spike_path"]):
                if row.get("EventTag") == "DATASET_COMMIT_REBUILD":
                    batches[(int(row["BatchId"]), row["Context"])].append(row)
            for (bid, ctx), rows in sorted(batches.items()):
                meta = _parse_context(ctx)
                near_ft = [
                    float(r["FrameTime_ms"])
                    for r in rows
                    if r["Phase"] != "BOUNDARY"
                    and isinstance(r.get("BatchElapsedMs"), (int, float))
                    and -5.0 <= float(r["BatchElapsedMs"]) <= 100.0
                    and isinstance(r.get("FrameTime_ms"), (int, float))
                ]
                commit_instances.append({
                    "device": device,
                    "run_id": run_id,
                    "batch_id": bid,
                    "samples": meta.get("samples"),
                    "active_charts": meta.get("activeCharts"),
                    "span_duration_ms": float(rows[0]["SpanDuration_ms"]),
                    "near_max_frame_time_ms": max(near_ft) if near_ft else None,
                    "managed_heap_delta_kb": float(rows[0]["ManagedHeapDelta_KB"]),
                })

    # Summarize network/dataset events by (device, event)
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

    # Summarize DATASET_COMMIT_REBUILD by (device, samples, active_charts)
    commit_summary = []
    commit_lookup = {}
    groups = defaultdict(list)
    for row in commit_instances:
        groups[(row["device"], row["samples"], row["active_charts"])].append(row)
    for (device, samples, ac), sub in sorted(groups.items()):
        spans = [r["span_duration_ms"] for r in sub]
        spikes = [r["near_max_frame_time_ms"] for r in sub if r["near_max_frame_time_ms"] is not None]
        rec = {
            "device": device,
            "samples": samples,
            "active_charts": ac,
            "n_commits": len(sub),
            "mean_span_ms": statistics.fmean(spans),
            "median_span_ms": statistics.median(spans),
            "mean_spike_ms": statistics.fmean(spikes) if spikes else None,
            "median_spike_ms": statistics.median(spikes) if spikes else None,
            "max_spike_ms": max(spikes) if spikes else None,
        }
        commit_summary.append(rec)
        commit_lookup[(device, samples, ac)] = rec

    write_csv(OUT / "network_dataset_instances.csv", event_instances)
    write_csv(OUT / "network_dataset_summary_by_device.csv", net_summary)
    write_csv(OUT / "dataset_commit_by_size.csv", commit_summary)

    # Thesis-friendly transposed network/dataset summary (events as rows, metrics as columns)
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

    # Thesis-friendly transposed DATASET_COMMIT_REBUILD by size (cases as rows, metrics as columns)
    commit_cases = sorted(commit_lookup.keys())
    write_transposed_csv(
        OUT / "dataset_commit_by_size_transposed.csv",
        [
            "Urządzenie – Zbiór (aktywne wykresy)",
            "Liczba zdarzeń",
            "Czas obsługi – średnia (mediana) [ms]",
            "Szczytowy czas klatki – średnia (mediana) [ms]",
        ],
        [
            [
                f"{dev_names[d]} – {s} próbek (wykresy={a})",
                commit_lookup[(d, s, a)]["n_commits"],
                format_mean_median(commit_lookup[(d, s, a)], "span_ms"),
                format_mean_median(commit_lookup[(d, s, a)], "spike_ms"),
            ]
            for d, s, a in commit_cases
        ],
    )

    # Chart: Median network & dataset durations (600 DPI Times New Roman)
    chart_events = ("UDP_DISCOVERY", "TCP_CONNECT", "HTTP_GET_DATASETS", "TCP_DATASET_TRANSFER")
    items = [
        (f"{dev}\n{EVENT_LABELS[ev]}", net_lookup.get((dev, ev), {}).get("median_duration_ms"), dev)
        for ev in chart_events
        for dev in DEVICES
    ]
    write_bar_png(OUT / "network_dataset_durations.png", "Mediana czasu operacji sieciowych i transferu zbioru (v0.8.2)", items, "Mediana czasu [ms]")

    print(f"Network/Dataset (v0.8.2): {len(event_instances)} zdarzeń sieciowych, {len(commit_instances)} commitów do {OUT}")


if __name__ == "__main__":
    main()
