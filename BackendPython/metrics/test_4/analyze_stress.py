"""Dataset-size stress test analysis for v0.9.2 (262 base from test_3 -> 1,048 -> 2,096 -> 8,384 -> 33,536 rows under 4 active charts)."""

from __future__ import annotations

import csv
import re
import statistics
from collections import defaultdict
from pathlib import Path

from analysis_common import (
    DEVICES,
    METRICS_DIR,
    RESULTS_DIR,
    discover_runs,
    format_mean_median,
    format_pl_number,
    parse_number,
    read_ovr_csv,
    read_semicolon_csv,
    write_bar_png,
    write_categorical_line_png,
    write_csv,
    write_transposed_csv,
)


OUT = RESULTS_DIR / "stress"
TEST3_RESULTS = METRICS_DIR.parent / "test_3" / "analysis_results"

# Exact file sizes in KiB (bytes / 1024) from BackendService/static/WalcarkaDuo_2025_05_26_13_5{7,6,5,4,3}.csv
STEP_META = {
    1: {"tier": "1x", "wire_rows": 262, "size_kb": 31.3, "label": "262 wiersze (1×, 31 KB, baza test_3)", "short": "262\n(31 KB)"},
    2: {"tier": "4x", "wire_rows": 1048, "size_kb": 123.2, "label": "1 048 wierszy (4×, 123 KB)", "short": "1 048\n(123 KB)"},
    3: {"tier": "8x", "wire_rows": 2096, "size_kb": 246.1, "label": "2 096 wierszy (8×, 246 KB, limit 2k)", "short": "2 096\n(246 KB)"},
    4: {"tier": "32x", "wire_rows": 8384, "size_kb": 983.4, "label": "8 384 wierszy (32×, 983 KB)", "short": "8 384\n(983 KB)"},
    5: {"tier": "128x", "wire_rows": 33536, "size_kb": 3932.9, "label": "33 536 wierszy (128×, 3 933 KB)", "short": "33 536\n(3 933 KB)"},
}
ALL_STEPS = (1, 2, 3, 4, 5)


def _read_comma_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as src:
        rows = []
        for raw in csv.DictReader(src):
            rec = {}
            for k, v in raw.items():
                if k is None:
                    continue
                num = parse_number(v)
                rec[k.strip()] = num if num is not None else (v or "").strip()
            rows.append(rec)
        return rows


def _parse_context(context: str) -> dict:
    parsed = {}
    for key, val in re.findall(r"(\w+)=([^,]+)", context or ""):
        try:
            parsed[key] = int(val)
        except ValueError:
            parsed[key] = val
    return parsed


def _load_test3_base() -> tuple[dict, dict]:
    """Load 262-row (1x, 31 KB) v0.9.2 CH4 baseline from test_3/analysis_results."""
    t3_ovr = {(r["device"], r["state"]): r for r in _read_comma_csv(TEST3_RESULTS / "scaling" / "scaling_ovr_summary.csv")}
    t3_uni = {(r["device"], r["state"]): r for r in _read_comma_csv(TEST3_RESULTS / "scaling" / "scaling_unity_summary.csv")}
    t3_net = {(r["device"], r["event"]): r for r in _read_comma_csv(TEST3_RESULTS / "network_dataset" / "network_dataset_summary_by_device.csv")}
    t3_ds = {
        (r["device"], int(r["active_charts"]), int(r["samples"])): r
        for r in _read_comma_csv(TEST3_RESULTS / "interactions" / "dataset_commit_by_load.csv")
        if isinstance(r.get("active_charts"), (int, float)) and isinstance(r.get("samples"), (int, float))
    }

    base_transfer = {}
    base_post = {}
    for dev in DEVICES:
        ovr = t3_ovr.get((dev, "CH4"), {})
        uni = t3_uni.get((dev, "CH4"), {})
        net = t3_net.get((dev, "TCP_DATASET_TRANSFER"), {})
        ds = t3_ds.get((dev, 4, 262), {})

        med_tr_ms = net.get("median_duration_ms")
        mean_tr_ms = net.get("mean_duration_ms")
        # Use median transfer duration for throughput on 262 rows to avoid cold-start outlier bias
        tp = (262.0 / (med_tr_ms / 1000.0)) if isinstance(med_tr_ms, (int, float)) and med_tr_ms > 0 else None

        base_transfer[dev] = {
            "device": dev,
            "step": 1,
            "tier": "1x",
            "wire_rows": 262,
            "size_kb": 31.3,
            "buffered_samples": 262,
            "n_trials": int(ds.get("n_commits", 0)) if ds else 0,
            "mean_transfer_ms": med_tr_ms,  # clean median from test_3 (262-row swap)
            "median_transfer_ms": med_tr_ms,
            "mean_transfer_s": (med_tr_ms / 1000.0) if isinstance(med_tr_ms, (int, float)) else None,
            "mean_throughput_rows_per_s": tp,
            "mean_commit_span_ms": ds.get("mean_span_ms"),
            "median_commit_span_ms": ds.get("median_span_ms"),
            "mean_commit_spike_ms": ds.get("mean_spike_ms"),
            "median_commit_spike_ms": ds.get("median_spike_ms"),
            "mean_ovr_transfer_fps": ovr.get("mean_average_frame_rate"),
            "mean_ovr_post_fps": ovr.get("mean_average_frame_rate"),
            "max_ovr_transfer_max_pss": ovr.get("max_app_pss_MB"),
            "max_ovr_post_pss": ovr.get("max_app_pss_MB"),
        }

        base_post[dev] = {
            "device": dev,
            "tier": "1x",
            "label": STEP_META[1]["label"],
            "ovr_n": int(ovr.get("n_samples", 0)) if ovr else 0,
            "unity_n": int(uni.get("n_samples", 0)) if uni else 0,
            "mean_unity_fps": uni.get("mean_WindowFPS"),
            "median_unity_fps": uni.get("median_WindowFPS"),
            "mean_unity_ft_ms": uni.get("mean_FrameTimeMean_ms"),
            "median_unity_p95_ms": uni.get("median_FrameTimeP95_ms"),
            "mean_ovr_fps": ovr.get("mean_average_frame_rate"),
            "mean_cpu_pct": ovr.get("mean_cpu_utilization_percentage"),
            "mean_gpu_pct": ovr.get("mean_gpu_utilization_percentage"),
            "mean_app_gpu_us": ovr.get("mean_app_gpu_time_microseconds"),
            "mean_pss_mb": ovr.get("mean_app_pss_MB"),
        }
    return base_transfer, base_post


def main() -> None:
    runs = discover_runs()
    instances = []
    rebuild_rows = []
    post_ovr_by_stage = defaultdict(list)
    post_fw_by_stage = defaultdict(list)

    base_transfer, base_post = _load_test3_base()

    for run in runs:
        device = run["device"]
        run_id = run["run_id"]
        ovr_rows = read_ovr_csv(run["ovr_path"])
        ovr_metrics = [r for r in ovr_rows if r.get("has_ovr_metrics")]

        open_s = defaultdict(list)
        wire_list, trans_list = [], []
        for r in ovr_rows:
            e = r.get("event", "")
            if e == "TCP_DATASET_WIRE_START":
                open_s[e].append(r["timestamp_ms"])
            elif e == "TCP_DATASET_WIRE_STOP" and open_s["TCP_DATASET_WIRE_START"]:
                s = open_s["TCP_DATASET_WIRE_START"].pop()
                wire_list.append((s, r["timestamp_ms"], r["timestamp_ms"] - s))
            elif e == "TCP_DATASET_TRANSFER_START":
                open_s[e].append(r["timestamp_ms"])
            elif e == "TCP_DATASET_TRANSFER_STOP" and open_s["TCP_DATASET_TRANSFER_START"]:
                s = open_s["TCP_DATASET_TRANSFER_START"].pop()
                trans_list.append((s, r["timestamp_ms"], r["timestamp_ms"] - s))

        ds_batches = []
        if run["frame_spike_path"]:
            grouped = defaultdict(list)
            for r in read_semicolon_csv(run["frame_spike_path"]):
                if r.get("EventTag") == "DATASET_COMMIT_REBUILD":
                    grouped[(int(r["BatchId"]), r["Context"])].append(r)
            for (bid, ctx), rows in sorted(grouped.items()):
                meta = _parse_context(ctx)
                near = [
                    float(r["FrameTime_ms"])
                    for r in rows
                    if r["Phase"] != "BOUNDARY"
                    and isinstance(r.get("BatchElapsedMs"), (int, float))
                    and -5.0 <= float(r["BatchElapsedMs"]) <= 150.0
                    and isinstance(r.get("FrameTime_ms"), (int, float))
                ]
                ds_batches.append({
                    "batch_id": bid,
                    "buffered_samples": meta.get("samples"),
                    "active_charts": meta.get("activeCharts"),
                    "commit_span_ms": float(rows[0]["SpanDuration_ms"]),
                    "commit_spike_ms": max(near) if near else None,
                    "commit_heap_kb": float(rows[0]["ManagedHeapDelta_KB"]),
                })

        for step_idx in (2, 3, 4, 5):
            idx0 = step_idx - 1
            if idx0 >= len(trans_list) or idx0 >= len(ds_batches):
                continue
            s_ms, e_ms, trans_ms = trans_list[idx0]
            wire_ms = wire_list[idx0][2] if idx0 < len(wire_list) else None
            commit = ds_batches[idx0]
            meta = STEP_META[step_idx]

            sub_ovr = [r for r in ovr_metrics if s_ms <= r["timestamp_ms"] <= e_ms]
            next_start = trans_list[idx0 + 1][0] if idx0 + 1 < len(trans_list) else e_ms + 10000.0
            post_ovr = [r for r in ovr_metrics if e_ms + 1000.0 <= r["timestamp_ms"] <= min(next_start - 500.0, e_ms + 8000.0)]

            throughput = meta["wire_rows"] / (trans_ms / 1000.0) if trans_ms > 0 else None
            instances.append({
                "device": device,
                "run_id": run_id,
                "step": step_idx,
                "tier": meta["tier"],
                "wire_rows": meta["wire_rows"],
                "size_kb": meta["size_kb"],
                "buffered_samples": commit["buffered_samples"],
                "active_charts": commit["active_charts"],
                "wire_ms": wire_ms,
                "transfer_ms": trans_ms,
                "transfer_s": trans_ms / 1000.0,
                "throughput_rows_per_s": throughput,
                "commit_span_ms": commit["commit_span_ms"],
                "commit_spike_ms": commit["commit_spike_ms"],
                "commit_heap_kb": commit["commit_heap_kb"],
                "ovr_transfer_n": len(sub_ovr),
                "ovr_transfer_fps": statistics.fmean(r["average_frame_rate"] for r in sub_ovr) if sub_ovr else None,
                "ovr_transfer_cpu": statistics.fmean(r["cpu_utilization_percentage"] for r in sub_ovr) if sub_ovr else None,
                "ovr_transfer_max_pss": max(r["app_pss_MB"] for r in sub_ovr) if sub_ovr else None,
                "ovr_post_fps": statistics.fmean(r["average_frame_rate"] for r in post_ovr) if post_ovr else None,
                "ovr_post_pss": max(r["app_pss_MB"] for r in post_ovr) if post_ovr else None,
            })

        cp_rows = read_semicolon_csv(run["chart_profiler_path"]) if run["chart_profiler_path"] else []
        fw_rows = read_semicolon_csv(run["frame_window_path"]) if run["frame_window_path"] else []
        for r in cp_rows:
            if r.get("RecordType") == "REBUILD":
                rebuild_rows.append({
                    "device": device,
                    "run_id": run_id,
                    "chart_object": r.get("ChartObject", ""),
                    "points": int(float(r["PointsProcessed"])),
                    "api_ms": float(r["RebuildOrAppendApi_ms"]),
                    "heap_kb": float(r["ManagedHeapDelta_KB"]),
                })

        commit_stops = [r["timestamp_ms"] for r in ovr_rows if r.get("event") == "DATASET_COMMIT_REBUILD_STOP"]
        if len(trans_list) >= 5 and len(commit_stops) >= 5 and ovr_metrics:
            end_t = max(r["timestamp_ms"] for r in ovr_metrics) + 1000.0
            stage_windows = [
                ("4x", commit_stops[1] + 500.0, trans_list[2][0] - 200.0),
                ("8x", commit_stops[2] + 500.0, trans_list[3][0] - 200.0),
                ("32x", commit_stops[3] + 500.0, trans_list[4][0] - 200.0),
                ("128x", commit_stops[4] + 500.0, end_t),
            ]
            for tier, s_win, e_win in stage_windows:
                for r in ovr_metrics:
                    if s_win <= r["timestamp_ms"] <= e_win:
                        post_ovr_by_stage[(device, tier)].append(r)

            ovr_acc = next((r["timestamp_ms"] for r in ovr_rows if r.get("event") == "PANEL_ACCEPT_PREPARE_START"), None)
            uni_rb = next((float(r["ElapsedMs"]) for r in cp_rows if r.get("RecordType") == "REBUILD" and isinstance(r.get("ElapsedMs"), (int, float))), None)
            if ovr_acc is not None and uni_rb is not None:
                offset = uni_rb - ovr_acc
                for tier, s_win, e_win in stage_windows:
                    for r in fw_rows:
                        if "ACTIVE_CHARTS_4" not in r.get("StateTag", ""):
                            continue
                        t_ovr = float(r["ElapsedMs"]) - offset
                        if s_win <= t_ovr <= e_win:
                            post_fw_by_stage[(device, tier)].append(r)

    # Aggregate stress summary by (device, step) including Step 1 base from test_3
    summary_rows = []
    lookup = {}
    for device in DEVICES:
        if device in base_transfer:
            summary_rows.append(base_transfer[device])
            lookup[(device, 1)] = base_transfer[device]
        for step_idx in (2, 3, 4, 5):
            sub = [r for r in instances if r["device"] == device and r["step"] == step_idx]
            if not sub:
                continue
            meta = STEP_META[step_idx]
            rec = {
                "device": device,
                "step": step_idx,
                "tier": meta["tier"],
                "wire_rows": meta["wire_rows"],
                "size_kb": meta["size_kb"],
                "buffered_samples": sub[0]["buffered_samples"],
                "n_trials": len(sub),
            }
            for field in ("wire_ms", "transfer_ms", "transfer_s", "throughput_rows_per_s", "commit_span_ms", "commit_spike_ms", "commit_heap_kb", "ovr_transfer_fps", "ovr_post_fps", "ovr_transfer_max_pss", "ovr_post_pss"):
                vals = [r[field] for r in sub if r.get(field) is not None]
                rec[f"mean_{field}"] = statistics.fmean(vals) if vals else None
                rec[f"median_{field}"] = statistics.median(vals) if vals else None
                rec[f"max_{field}"] = max(vals) if vals else None
            summary_rows.append(rec)
            lookup[(device, step_idx)] = rec

    rb_summary = []
    for device in DEVICES:
        for pts in sorted({r["points"] for r in rebuild_rows if r["device"] == device}):
            sub = [r for r in rebuild_rows if r["device"] == device and r["points"] == pts]
            rb_summary.append({
                "device": device,
                "points": pts,
                "n_rebuilds": len(sub),
                "mean_api_ms": statistics.fmean(r["api_ms"] for r in sub),
                "median_api_ms": statistics.median(r["api_ms"] for r in sub),
                "max_api_ms": max(r["api_ms"] for r in sub),
                "mean_heap_kb": statistics.fmean(r["heap_kb"] for r in sub),
                "median_heap_kb": statistics.median(r["heap_kb"] for r in sub),
            })

    write_csv(OUT / "stress_instances.csv", instances)
    write_csv(OUT / "stress_summary_by_size.csv", summary_rows)
    write_csv(OUT / "stress_chart_rebuild_by_points.csv", rb_summary)

    dev_names = {"Q2": "Quest 2", "Q3": "Quest 3"}
    write_transposed_csv(
        OUT / "stress_summary_by_size_transposed.csv",
        [
            "Urządzenie – Zbiór (4 aktywne wykresy)",
            "Próby",
            "Transfer TCP – śr. (med.) [ms]",
            "Przepustowość [próbek/s]",
            "Commit – śr. (med.) [ms]",
            "Skok klatki commit – śr. (med.) [ms]",
            "OVR FPS (transfer / po)",
            "Max PSS [MB]",
        ],
        [
            [
                f"{dev_names[r['device']]} – {STEP_META[r['step']]['label']}",
                r["n_trials"],
                format_mean_median(r, "transfer_ms", 1),
                format_pl_number(r.get("mean_throughput_rows_per_s"), 0),
                format_mean_median(r, "commit_span_ms", 2),
                format_mean_median(r, "commit_spike_ms", 1),
                f"{format_pl_number(r.get('mean_ovr_transfer_fps'), 1)} / {format_pl_number(r.get('mean_ovr_post_fps'), 1)}",
                format_pl_number(r.get("max_ovr_transfer_max_pss") or r.get("max_ovr_post_pss"), 0),
            ]
            for r in summary_rows
        ],
    )

    write_transposed_csv(
        OUT / "stress_chart_rebuild_by_points_transposed.csv",
        [
            "Urządzenie – Punkty w wykresie",
            "Przebudowania",
            "Czas API XCharts – śr. (med.) [ms]",
            "Max API [ms]",
            "Przyrost sterty – śr. (med.) [KB]",
        ],
        [
            [
                f"{dev_names[r['device']]} – {r['points']} pkt",
                r["n_rebuilds"],
                format_mean_median(r, "api_ms", 2),
                format_pl_number(r.get("max_api_ms"), 2),
                format_mean_median(r, "heap_kb", 1),
            ]
            for r in rb_summary
        ],
    )

    # 600 DPI Bar Charts (now including 262 base from test_3 + KB sizes)
    write_bar_png(
        OUT / "stress_transfer_time_by_size.png",
        "Czas transferu TCP zbioru wg rozmiaru (4 aktywne wykresy)",
        [
            (f"{dev}\n{STEP_META[s]['short']}", lookup.get((dev, s), {}).get("mean_transfer_s"), dev)
            for s in ALL_STEPS
            for dev in DEVICES
        ],
        "Średni czas transferu [s]",
    )

    write_bar_png(
        OUT / "stress_commit_spike_by_size.png",
        "Skok czasu klatki przy commit bufora (limit 2 000 próbek)",
        [
            (f"{dev}\n{STEP_META[s]['short']}", lookup.get((dev, s), {}).get("mean_commit_spike_ms"), dev)
            for s in ALL_STEPS
            for dev in DEVICES
        ],
        "Średni skok czasu klatki [ms]",
    )

    write_bar_png(
        OUT / "stress_fps_during_transfer.png",
        "Średni FPS (OVR) podczas transferu zbioru wg rozmiaru",
        [
            (f"{dev}\n{STEP_META[s]['short']}", lookup.get((dev, s), {}).get("mean_ovr_transfer_fps"), dev)
            for s in ALL_STEPS
            for dev in DEVICES
        ],
        "Średni FPS (OVR)",
    )

    write_bar_png(
        OUT / "stress_pss_by_size.png",
        "Maksymalne zużycie pamięci PSS wg rozmiaru zbioru",
        [
            (f"{dev}\n{STEP_META[s]['short']}", lookup.get((dev, s), {}).get("max_ovr_transfer_max_pss") or lookup.get((dev, s), {}).get("max_ovr_post_pss"), dev)
            for s in ALL_STEPS
            for dev in DEVICES
        ],
        "Maksymalna pamięć PSS [MB]",
    )

    # Post-commit steady-state performance (1x base from test_3 CH4 + 4x..128x from test_4)
    post_summary = []
    post_lookup = {}
    for device in DEVICES:
        if device in base_post:
            post_summary.append(base_post[device])
            post_lookup[(device, "1x")] = base_post[device]
        for step_idx in (2, 3, 4, 5):
            tier = STEP_META[step_idx]["tier"]
            label = STEP_META[step_idx]["label"]
            orows = post_ovr_by_stage[(device, tier)]
            frows = post_fw_by_stage[(device, tier)]
            if not orows and not frows:
                continue
            rec = {
                "device": device,
                "tier": tier,
                "label": label,
                "ovr_n": len(orows),
                "unity_n": len(frows),
                "mean_unity_fps": statistics.fmean(r["WindowFPS"] for r in frows) if frows else None,
                "median_unity_fps": statistics.median(r["WindowFPS"] for r in frows) if frows else None,
                "mean_unity_ft_ms": statistics.fmean(r["FrameTimeMean_ms"] for r in frows) if frows else None,
                "median_unity_p95_ms": statistics.median(r["FrameTimeP95_ms"] for r in frows) if frows else None,
                "mean_ovr_fps": statistics.fmean(r["average_frame_rate"] for r in orows) if orows else None,
                "mean_cpu_pct": statistics.fmean(r["cpu_utilization_percentage"] for r in orows) if orows else None,
                "mean_gpu_pct": statistics.fmean(r["gpu_utilization_percentage"] for r in orows) if orows else None,
                "mean_app_gpu_us": statistics.fmean(r["app_gpu_time_microseconds"] for r in orows) if orows else None,
                "mean_pss_mb": statistics.fmean(r["app_pss_MB"] for r in orows) if orows else None,
            }
            post_summary.append(rec)
            post_lookup[(device, tier)] = rec

    write_csv(OUT / "stress_post_commit_performance.csv", post_summary)
    write_transposed_csv(
        OUT / "stress_post_commit_performance_transposed.csv",
        [
            "Urządzenie – Zbiór (stan ustalony po transferze)",
            "Okna [s]",
            "FPS Unity – śr. (med.)",
            "Czas klatki – śr. [ms]",
            "OVR FPS",
            "CPU [%]",
            "GPU [%]",
            "GPU apl. [µs]",
            "PSS [MB]",
        ],
        [
            [
                f"{dev_names[r['device']]} – {r['label']}",
                r["unity_n"],
                format_mean_median(r, "unity_fps", 2),
                format_pl_number(r.get("mean_unity_ft_ms"), 2),
                format_pl_number(r.get("mean_ovr_fps"), 1),
                format_pl_number(r.get("mean_cpu_pct"), 1),
                format_pl_number(r.get("mean_gpu_pct"), 1),
                format_pl_number(r.get("mean_app_gpu_us"), 0),
                format_pl_number(r.get("mean_pss_mb"), 0),
            ]
            for r in post_summary
        ],
    )

    tiers_all = [STEP_META[s]["tier"] for s in ALL_STEPS]
    x_short = [f"{STEP_META[s]['wire_rows']:,}".replace(",", " ") + f"\n({STEP_META[s]['tier']}, {format_pl_number(STEP_META[s]['size_kb'], 0)} KB)" for s in ALL_STEPS]
    write_categorical_line_png(
        OUT / "stress_dataset_size_vs_fps_after.png",
        "Zależność między wielkością zbioru a FPS (po zakończeniu transferu)",
        x_short,
        [
            {
                "label": f"{dev} – FPS Unity (po transferze)",
                "group": dev,
                "linestyle": "-",
                "marker": "o",
                "values": [post_lookup.get((dev, t), {}).get("mean_unity_fps") for t in tiers_all],
            }
            for dev in DEVICES
        ],
        y_label="Średni FPS (Unity 72 Hz)",
        x_label="Rozmiar zbioru danych — liczba wierszy (mnożnik, rozmiar pliku) [4 wykresy]",
    )

    write_categorical_line_png(
        OUT / "stress_dataset_size_vs_cpu_gpu.png",
        "Zależność między wielkością zbioru a obciążeniem CPU i GPU (po transferze)",
        x_short,
        [
            {
                "label": f"{dev} – CPU [%]",
                "group": dev,
                "linestyle": "-",
                "marker": "o",
                "values": [post_lookup.get((dev, t), {}).get("mean_cpu_pct") for t in tiers_all],
            }
            for dev in DEVICES
        ] + [
            {
                "label": f"{dev} – GPU [%]",
                "group": dev,
                "linestyle": "--",
                "marker": "s",
                "values": [post_lookup.get((dev, t), {}).get("mean_gpu_pct") for t in tiers_all],
            }
            for dev in DEVICES
        ],
        y_label="Wykorzystanie [%]",
        x_label="Rozmiar zbioru danych — liczba wierszy (mnożnik, rozmiar pliku) [4 wykresy]",
    )

    print(f"Stress test (test_4 + test_3 base): {len(instances)} prób transferu, {len(rebuild_rows)} przebudowań do {OUT}")


if __name__ == "__main__":
    main()

