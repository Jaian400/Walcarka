"""Pool network event captures across all 5 GHz recordings by device and event."""

from __future__ import annotations

from analysis_common import (
    RESULTS_DIR,
    aggregate_event_instances,
    discover_event_instances,
    format_mean_median,
    format_pl_number,
    write_bar_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "network"
NETWORK_EVENTS = {"UDP_DISCOVERY", "TCP_CONNECT", "TCP_DATA_STREAM"}


def main() -> None:
    instances = discover_event_instances(NETWORK_EVENTS)
    summary = aggregate_event_instances(instances)
    for row in summary:
        row["aggregation_scope"] = "all 5 GHz recordings pooled by device and event"

    write_csv(OUT / "network_event_instances.csv", instances)
    write_csv(OUT / "network_summary_by_device_event.csv", summary)
    grouped = {(row["device"], row["event"]): row for row in summary}
    cases = [
        (device, event)
        for device in ("Q2", "Q3")
        for event in ("UDP_DISCOVERY", "TCP_CONNECT", "TCP_DATA_STREAM")
    ]
    device_labels = {"Q2": "Quest 2", "Q3": "Quest 3"}
    columns = [f"{device_labels[device]} – {event}" for device, event in cases]
    metric_fields = (
        ("Średni FPS", "average_frame_rate"),
        ("Wykorzystanie CPU [%]", "cpu_utilization_percentage"),
        ("Wykorzystanie GPU [%]", "gpu_utilization_percentage"),
        ("Horyzont predykcji pozy [ms]", "average_prediction_ms"),
    )
    ovr_sample_counts = [
        int(round((row.get("mean_metric_sample_count") or 0) * row.get("n_events", 0)))
        if row else 0
        for row in (grouped.get(case) for case in cases)
    ]
    event_counts = [grouped.get(case, {}).get("n_events", 0) for case in cases]
    table_rows = [
        ["Liczba eventów", *event_counts],
        ["Liczba próbek OVR", *ovr_sample_counts],
        [
            "Czas trwania – średnia (mediana) [ms]",
            *(format_mean_median(grouped.get(case, {}), "duration_ms") for case in cases),
        ],
        [
            "Czas trwania – min / max [ms]",
            *(
                f"{format_pl_number(grouped.get(case, {}).get('min_duration_ms'))} / {format_pl_number(grouped.get(case, {}).get('max_duration_ms'))}"
                if grouped.get(case, {}).get("min_duration_ms") is not None else "—"
                for case in cases
            ),
        ],
    ]
    for label, metric in metric_fields:
        values = [format_pl_number(grouped.get(case, {}).get(f"mean_{metric}")) for case in cases]
        table_rows.append([label, *values])
    write_transposed_csv(
        OUT / "network_summary_by_device_event_transposed.csv",
        ["Metryka", *columns],
        table_rows,
    )

    duration_items = []
    fps_items = []
    tcp_data_stream_fps_items = []
    for row in summary:
        device, event = row["device"], row["event"]
        event_label = {
            "UDP_DISCOVERY": "Wykrywanie\nUDP",
            "TCP_CONNECT": "Nawiązanie\nTCP",
            "TCP_DATA_STREAM": "Strumień danych\nTCP",
        }[event]
        label = f'{device}\n{event_label}'
        duration_items.append((label, row.get("mean_duration_ms"), device))
        fps_items.append((label, row.get("mean_average_frame_rate"), device))
        if event == "TCP_DATA_STREAM":
            tcp_data_stream_fps_items.append((device, row.get("mean_average_frame_rate"), device))

    write_bar_png(OUT / "network_mean_duration.png", "Średni czas eventu sieciowego ze wszystkich zapisów", duration_items, "Czas [ms]")
    write_bar_png(OUT / "network_mean_fps.png", "Średni FPS podczas eventu sieciowego", fps_items, "FPS")
    write_bar_png(
        OUT / "network_mean_fps_tcp_data_stream.png",
        "Średni FPS podczas TCP_DATA_STREAM",
        tcp_data_stream_fps_items,
        "FPS",
    )

    print(f"Sieć: połączono {len(instances)} wystąpień eventów z 5 GHz; podsumowania: {len(summary)} grup do {OUT}")


if __name__ == "__main__":
    main()

