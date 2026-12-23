"""Direct architectural comparison: Stage 3 (v0.8.2, test_2) vs Stage 4 (v0.9.2, test_3)."""

from __future__ import annotations

from analysis_common import (
    DEVICES,
    RESULTS_DIR,
    TEST2_RESULTS_DIR,
    format_mean_median,
    format_pl_number,
    read_comma_csv,
    write_bar_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "v082_vs_v092"


def _index(rows: list[dict], *keys: str) -> dict:
    return {tuple(r[k] for k in keys): r for r in rows}


def main() -> None:
    # Load v0.8.2 (test_2) summaries
    t2_ovr = _index(read_comma_csv(TEST2_RESULTS_DIR / "steady_state" / "steady_state_ovr_summary.csv"), "device", "state")
    t2_uni = _index(read_comma_csv(TEST2_RESULTS_DIR / "steady_state" / "steady_state_unity_summary.csv"), "device", "state")
    t2_ps = _index(read_comma_csv(TEST2_RESULTS_DIR / "page_switch" / "page_switch_summary_by_device.csv"), "device")
    t2_net = _index(read_comma_csv(TEST2_RESULTS_DIR / "network_dataset" / "network_dataset_summary_by_device.csv"), "device", "event")

    # Load v0.9.2 (test_3) summaries
    t3_ovr = _index(read_comma_csv(RESULTS_DIR / "scaling" / "scaling_ovr_summary.csv"), "device", "state")
    t3_uni = _index(read_comma_csv(RESULTS_DIR / "scaling" / "scaling_unity_summary.csv"), "device", "state")
    t3_int = _index(read_comma_csv(RESULTS_DIR / "interactions" / "interactions_summary.csv"), "device", "event_tag")

    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}

    # 1. Steady-state architectural comparison: v0.8.2 (2 charts) vs v0.9.2 (2 charts) vs v0.9.2 (4 charts) + Scatter
    steady_rows = []
    configs = (
        ("v0.8.2 (2 wykr. Line/Bar)", "v082", "CH2_LINE", t2_ovr, t2_uni),
        ("v0.9.2 (2 wykr. Line/Bar)", "v092", "CH2", t3_ovr, t3_uni),
        ("v0.9.2 (4 wykr. Line/Bar)", "v092", "CH4", t3_ovr, t3_uni),
        ("v0.8.2 (Scatter)", "v082", "SCATTER", t2_ovr, t2_uni),
        ("v0.9.2 (4 wykr. + Scatter)", "v092", "CH4_SCATTER", t3_ovr, t3_uni),
    )
    for dev in DEVICES:
        for label, ver, state, ovr_map, uni_map in configs:
            o = ovr_map.get((dev, state), {})
            u = uni_map.get((dev, state), {})
            steady_rows.append({
                "device": dev,
                "version": ver,
                "config_label": f"{dev_names[dev]} – {label}",
                "state": state,
                "unity_windows_n": u.get("n_samples"),
                "unity_mean_fps": u.get("mean_WindowFPS"),
                "unity_median_fps": u.get("median_WindowFPS"),
                "unity_p50_ms": u.get("median_FrameTimeP50_ms"),
                "unity_p95_ms": u.get("median_FrameTimeP95_ms"),
                "unity_p99_ms": u.get("median_FrameTimeP99_ms"),
                "ovr_samples_n": o.get("n_samples"),
                "ovr_mean_cpu_pct": o.get("mean_cpu_utilization_percentage"),
                "ovr_mean_gpu_pct": o.get("mean_gpu_utilization_percentage"),
                "ovr_mean_app_gpu_us": o.get("mean_app_gpu_time_microseconds"),
                "ovr_mean_timewarp_us": o.get("mean_timewarp_gpu_time_microseconds"),
                "ovr_mean_pss_mb": o.get("mean_app_pss_MB"),
                "ovr_stale_sum": o.get("stale_frame_sum"),
            })

    write_csv(OUT / "v082_vs_v092_steady_state.csv", steady_rows)
    write_transposed_csv(
        OUT / "v082_vs_v092_steady_state_transposed.csv",
        [
            "Konfiguracja",
            "Okna [s]",
            "FPS Unity – śr. (med.)",
            "p50 / p95 / p99 [ms]",
            "CPU [%]",
            "GPU [%]",
            "GPU apl. [µs]",
            "PSS [MB]",
        ],
        [
            [
                r["config_label"],
                int(r["unity_windows_n"]) if r["unity_windows_n"] else 0,
                f"{format_pl_number(r['unity_mean_fps'])} ({format_pl_number(r['unity_median_fps'])})",
                f"{format_pl_number(r['unity_p50_ms'])} / {format_pl_number(r['unity_p95_ms'])} / {format_pl_number(r['unity_p99_ms'])}",
                format_pl_number(r["ovr_mean_cpu_pct"]),
                format_pl_number(r["ovr_mean_gpu_pct"]),
                format_pl_number(r["ovr_mean_app_gpu_us"], 0),
                format_pl_number(r["ovr_mean_pss_mb"]),
            ]
            for r in steady_rows
        ],
    )

    # 2. Interaction comparison: PAGE_SWITCH_V082 vs PAGE_SWITCH_V092 + v0.9.2 one-time panel placement
    int_rows = []
    for dev in DEVICES:
        ps2 = t2_ps.get((dev,), {})
        ps3 = t3_int.get((dev, "PAGE_SWITCH_V092"), {})
        acc3 = t3_int.get((dev, "PANEL_ACCEPT_PREPARE"), {})
        conf3 = t3_int.get((dev, "PANEL_PLACEMENT_CONFIRM"), {})
        ds2 = t2_net.get((dev, "DATASET_COMMIT_REBUILD"), {})
        ds3 = t3_int.get((dev, "DATASET_COMMIT_REBUILD"), {})

        int_rows.extend([
            {
                "label": f"{dev_names[dev]} – v0.8.2 PAGE_SWITCH_V082",
                "n": ps2.get("n_switches"),
                "span": format_mean_median(ps2, "span_ms"),
                "spike": format_mean_median(ps2, "spike_ms"),
                "p95_spike": format_pl_number(ps2.get("p95_spike_ms")),
                "over_2f": format_pl_number(ps2.get("pct_over_27_78ms"), 1),
            },
            {
                "label": f"{dev_names[dev]} – v0.9.2 PAGE_SWITCH_V092",
                "n": ps3.get("n_events"),
                "span": format_mean_median(ps3, "span_ms"),
                "spike": format_mean_median(ps3, "spike_ms"),
                "p95_spike": format_pl_number(ps3.get("p95_spike_ms")),
                "over_2f": format_pl_number(ps3.get("pct_over_27_78ms"), 1),
            },
            {
                "label": f"{dev_names[dev]} – v0.9.2 PANEL_ACCEPT_PREPARE",
                "n": acc3.get("n_events"),
                "span": format_mean_median(acc3, "span_ms"),
                "spike": format_mean_median(acc3, "spike_ms"),
                "p95_spike": format_pl_number(acc3.get("p95_spike_ms")),
                "over_2f": format_pl_number(acc3.get("pct_over_27_78ms"), 1),
            },
            {
                "label": f"{dev_names[dev]} – v0.9.2 PANEL_PLACEMENT_CONFIRM",
                "n": conf3.get("n_events"),
                "span": format_mean_median(conf3, "span_ms"),
                "spike": format_mean_median(conf3, "spike_ms"),
                "p95_spike": format_pl_number(conf3.get("p95_spike_ms")),
                "over_2f": format_pl_number(conf3.get("pct_over_27_78ms"), 1),
            },
            {
                "label": f"{dev_names[dev]} – v0.8.2 DATASET_COMMIT (<=1 wykr.)",
                "n": ds2.get("n_events"),
                "span": format_mean_median(ds2, "duration_ms"),
                "spike": "—",
                "p95_spike": "—",
                "over_2f": "—",
            },
            {
                "label": f"{dev_names[dev]} – v0.9.2 DATASET_COMMIT (do 4 wykr.)",
                "n": ds3.get("n_events"),
                "span": format_mean_median(ds3, "span_ms"),
                "spike": format_mean_median(ds3, "spike_ms"),
                "p95_spike": format_pl_number(ds3.get("p95_spike_ms")),
                "over_2f": format_pl_number(ds3.get("pct_over_27_78ms"), 1),
            },
        ])

    write_transposed_csv(
        OUT / "v082_vs_v092_interactions_transposed.csv",
        [
            "Urządzenie – Wersja i operacja",
            "Liczba",
            "Czas obsługi – śr. (med.) [ms]",
            "Skok klatki – śr. (med.) [ms]",
            "p95 skoku [ms]",
            "Udział > 27,78 ms [%]",
        ],
        [[r["label"], int(r["n"]) if r["n"] else 0, r["span"], r["spike"], r["p95_spike"], r["over_2f"]] for r in int_rows],
    )

    # 3. Comparison Charts (600 DPI Times New Roman)
    # 3a. FPS comparison: v0.8.2 (2 ch) vs v0.9.2 (2 ch) vs v0.9.2 (4 ch)
    write_bar_png(
        OUT / "v082_vs_v092_fps.png",
        "Porównanie FPS (Unity 72 Hz): v0.8.2 vs v0.9.2",
        [
            ("Q2\nv0.8.2\n(2 wykr.)", t2_uni.get(("Q2", "CH2_LINE"), {}).get("mean_WindowFPS"), "Q2"),
            ("Q2\nv0.9.2\n(2 wykr.)", t3_uni.get(("Q2", "CH2"), {}).get("mean_WindowFPS"), "Q2"),
            ("Q2\nv0.9.2\n(4 wykr.)", t3_uni.get(("Q2", "CH4"), {}).get("mean_WindowFPS"), "Q2"),
            ("Q3\nv0.8.2\n(2 wykr.)", t2_uni.get(("Q3", "CH2_LINE"), {}).get("mean_WindowFPS"), "Q3"),
            ("Q3\nv0.9.2\n(2 wykr.)", t3_uni.get(("Q3", "CH2"), {}).get("mean_WindowFPS"), "Q3"),
            ("Q3\nv0.9.2\n(4 wykr.)", t3_uni.get(("Q3", "CH4"), {}).get("mean_WindowFPS"), "Q3"),
        ],
        "Średni FPS (Unity 72 Hz)",
    )

    # 3b. CPU & GPU comparison: v0.8.2 (2 ch) vs v0.9.2 (4 ch)
    write_bar_png(
        OUT / "v082_vs_v092_cpu_gpu.png",
        "Obciążenie CPU i GPU: v0.8.2 (2 wykr.) vs v0.9.2 (4 wykr.)",
        [
            ("Q2 CPU\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q2", "CH2_LINE"), {}).get("mean_cpu_utilization_percentage"), "Q2"),
            ("Q2 CPU\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q2", "CH4"), {}).get("mean_cpu_utilization_percentage"), "Q2"),
            ("Q3 CPU\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q3", "CH2_LINE"), {}).get("mean_cpu_utilization_percentage"), "Q3"),
            ("Q3 CPU\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q3", "CH4"), {}).get("mean_cpu_utilization_percentage"), "Q3"),
            ("Q2 GPU\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q2", "CH2_LINE"), {}).get("mean_gpu_utilization_percentage"), "Q2"),
            ("Q2 GPU\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q2", "CH4"), {}).get("mean_gpu_utilization_percentage"), "Q2"),
            ("Q3 GPU\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q3", "CH2_LINE"), {}).get("mean_gpu_utilization_percentage"), "Q3"),
            ("Q3 GPU\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q3", "CH4"), {}).get("mean_gpu_utilization_percentage"), "Q3"),
        ],
        "Wykorzystanie [%]",
    )

    # 3c. Page switch spike comparison: v0.8.2 vs v0.9.2
    write_bar_png(
        OUT / "v082_vs_v092_page_switch.png",
        "Przełączanie stron: v0.8.2 vs v0.9.2 (mediana)",
        [
            ("Q2\nv0.8.2\nObsługa", t2_ps.get(("Q2",), {}).get("median_span_ms"), "Q2"),
            ("Q2\nv0.9.2\nObsługa", t3_int.get(("Q2", "PAGE_SWITCH_V092"), {}).get("median_span_ms"), "Q2"),
            ("Q3\nv0.8.2\nObsługa", t2_ps.get(("Q3",), {}).get("median_span_ms"), "Q3"),
            ("Q3\nv0.9.2\nObsługa", t3_int.get(("Q3", "PAGE_SWITCH_V092"), {}).get("median_span_ms"), "Q3"),
            ("Q2\nv0.8.2\nSkok klatki", t2_ps.get(("Q2",), {}).get("median_spike_ms"), "Q2"),
            ("Q2\nv0.9.2\nSkok klatki", t3_int.get(("Q2", "PAGE_SWITCH_V092"), {}).get("median_spike_ms"), "Q2"),
            ("Q3\nv0.8.2\nSkok klatki", t2_ps.get(("Q3",), {}).get("median_spike_ms"), "Q3"),
            ("Q3\nv0.9.2\nSkok klatki", t3_int.get(("Q3", "PAGE_SWITCH_V092"), {}).get("median_spike_ms"), "Q3"),
        ],
        "Mediana czasu [ms]",
    )

    # 3d. Memory PSS comparison: v0.8.2 (2 ch) vs v0.9.2 (2 ch) vs v0.9.2 (4 ch)
    write_bar_png(
        OUT / "v082_vs_v092_pss.png",
        "Pamięć PSS: v0.8.2 (2 wykr.) vs v0.9.2 (2 i 4 wykr.)",
        [
            ("Q2\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q2", "CH2_LINE"), {}).get("mean_app_pss_MB"), "Q2"),
            ("Q2\nv0.9.2\n(2 wykr.)", t3_ovr.get(("Q2", "CH2"), {}).get("mean_app_pss_MB"), "Q2"),
            ("Q2\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q2", "CH4"), {}).get("mean_app_pss_MB"), "Q2"),
            ("Q3\nv0.8.2\n(2 wykr.)", t2_ovr.get(("Q3", "CH2_LINE"), {}).get("mean_app_pss_MB"), "Q3"),
            ("Q3\nv0.9.2\n(2 wykr.)", t3_ovr.get(("Q3", "CH2"), {}).get("mean_app_pss_MB"), "Q3"),
            ("Q3\nv0.9.2\n(4 wykr.)", t3_ovr.get(("Q3", "CH4"), {}).get("mean_app_pss_MB"), "Q3"),
        ],
        "Pamięć PSS [MB]",
    )

    print(f"Comparison v0.8.2 vs v0.9.2: zapisano tabele i 4 wykresy do {OUT}")


if __name__ == "__main__":
    main()
