"""Pool PNG download/embed event captures across all 5 GHz recordings."""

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


OUT = RESULTS_DIR / "png"
PNG_EVENTS = {"PLOT_TEXTURE_DOWNLOAD", "PLOT_TEXTURE_EMBED"}
GAPS = [
    ("Rozmiar pliku i wymiary PNG", "brak", "Nie ma ich w wyciętych OVR eventach."),
    ("Czas HTTP osobno", "brak", "PLOT_TEXTURE_DOWNLOAD obejmuje pobieranie i dekodowanie PNG."),
    ("Czas dekodowania osobno", "częściowo", "LoadImage mieści się w czasie pobierania; brak osobnego stopera dekodowania."),
    ("Czas do pierwszej widocznej klatki", "częściowo", "Dostępne są próbki klatek po evencie; brak znacznika zakończenia renderowania tekstury."),
    ("FPS i czas klatki podczas pobierania", "dostępne dla zapisów z profilerem klatek", "Próbki klatek i image_transfer_results pozwalają ocenić wpływ na płynność; pamięć jest tylko przybliżeniem managed heap."),
]


def main() -> None:
    instances = discover_event_instances(PNG_EVENTS)
    summary = aggregate_event_instances(instances)

    write_csv(OUT / "png_event_instances.csv", instances)
    write_csv(OUT / "png_summary_by_device_event.csv", summary)
    write_csv(OUT / "png_data_gaps.csv", [
        {"measure": measure, "availability": status, "note": note}
        for measure, status, note in GAPS
    ])

    grouped = {(row["device"], row["event"]): row for row in summary}
    cases = [
        ("Q2", "PLOT_TEXTURE_DOWNLOAD"),
        ("Q2", "PLOT_TEXTURE_EMBED"),
        ("Q3", "PLOT_TEXTURE_DOWNLOAD"),
        ("Q3", "PLOT_TEXTURE_EMBED"),
    ]
    device_labels = {"Q2": "Quest 2", "Q3": "Quest 3"}
    event_labels = {
        "PLOT_TEXTURE_DOWNLOAD": "Pobieranie PNG",
        "PLOT_TEXTURE_EMBED": "Przypisanie tekstury",
    }
    columns = [f"{device_labels[device]} – {event}" for device, event in cases]
    rows = [
        ["Liczba eventów", *(grouped.get(case, {}).get("n_events", 0) for case in cases)],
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
        [
            "Średni FPS",
            *(format_pl_number(grouped.get(case, {}).get("mean_average_frame_rate")) for case in cases),
        ],
        [
            "Wykorzystanie CPU [%]",
            *(format_pl_number(grouped.get(case, {}).get("mean_cpu_utilization_percentage")) for case in cases),
        ],
        [
            "Wykorzystanie GPU [%]",
            *(format_pl_number(grouped.get(case, {}).get("mean_gpu_utilization_percentage")) for case in cases),
        ],
        [
            "Pamięć PSS [MB]",
            *(format_pl_number(grouped.get(case, {}).get("mean_app_pss_MB")) for case in cases),
        ],
    ]
    write_transposed_csv(
        OUT / "png_summary_by_device_event_transposed.csv",
        ["Metryka", *columns],
        rows,
    )

    duration_items = []
    fps_items = []
    for row in summary:
        event_label = {
            "PLOT_TEXTURE_DOWNLOAD": "Pobieranie PNG",
            "PLOT_TEXTURE_EMBED": "Przypisanie tekstury",
        }.get(row["event"], row["event"])
        label = f'{row["device"]}\n{event_label}'
        duration_items.append((label, row.get("mean_duration_ms"), row["device"]))
        fps_items.append((label, row.get("mean_average_frame_rate"), row["device"]))
    write_bar_png(OUT / "png_mean_event_duration.png", "Pobranie PNG i przypisanie tekstury", duration_items, "Czas [ms]")
    write_bar_png(OUT / "png_mean_fps.png", "Średni FPS podczas eventów PNG", fps_items, "FPS")

    print(f"PNG: połączono {len(instances)} wystąpień eventów ze wszystkich zapisów 5 GHz do {OUT}")
    print("Czasy PNG pochodzą ze znaczników eventów; osobne HTTP i dekodowanie nie są mierzone.")


if __name__ == "__main__":
    main()

