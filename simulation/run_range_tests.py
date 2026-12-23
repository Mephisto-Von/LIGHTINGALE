#!/usr/bin/env python3
"""LIGHTINGALE simulated range sweep (100 m .. 5 km).

Produces model output only — every file written here is labelled
``simulated-model`` and is NOT field data. Run the same table on real hardware
with ``docs/field-test-protocol.md`` and import those measurements with
``simulation/ingest_field_data.py``; the importer writes separate
``field_results.*`` files and can chart measured vs model side by side.

Usage:
    python simulation/run_range_tests.py
    python simulation/run_range_tests.py --trials 400 --seed 7
    python -m simulation.run_range_tests --no-charts
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from simulation.charts import (  # noqa: E402
    ENV_COLORS,
    ENV_MARKERS,
    PALETTE,
    SIM_NOTICE,
    add_footer,
    get_pyplot,
    save_figure,
    style_axes,
)
from simulation.link_model import (  # noqa: E402
    DEFAULT_ACK_BYTES,
    DEFAULT_ATTEMPTS,
    DEFAULT_RELAY_TURNAROUND_S,
    DEFAULT_RETRY_GAP_S,
    DEFAULT_RX_GAIN_DBI,
    DEFAULT_RX_LOSS_DB,
    DEFAULT_SOS_BYTES,
    DEFAULT_TX_GAIN_DBI,
    DEFAULT_TX_LOSS_DB,
    DEFAULT_TX_POWER_DBM,
    DISTANCES_M,
    ENVIRONMENTS,
    LORA_PROFILE,
    LinkEnvironment,
    sweep_range,
)

CSV_FIELDS: list[str] = [
    "data_kind",
    "environment",
    "environment_label",
    "distance_m",
    "trials",
    "attempts_max",
    "delivered_trials",
    "delivery_probability",
    "single_attempt_probability",
    "mean_rssi_dbm",
    "mean_snr_db",
    "mean_margin_db",
    "delivered_rssi_mean_dbm",
    "sos_airtime_s",
    "ack_airtime_s",
    "delivery_time_mean_s",
    "delivery_time_median_s",
    "delivery_time_p95_s",
    "delivery_time_min_s",
    "delivery_time_max_s",
    "failed_trials",
    "seed",
]


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            out = {}
            for key in CSV_FIELDS:
                val = row.get(key)
                if key in (
                    "delivery_probability",
                    "single_attempt_probability",
                    "mean_rssi_dbm",
                    "mean_snr_db",
                    "mean_margin_db",
                    "delivered_rssi_mean_dbm",
                    "sos_airtime_s",
                    "ack_airtime_s",
                    "delivery_time_mean_s",
                    "delivery_time_median_s",
                    "delivery_time_p95_s",
                    "delivery_time_min_s",
                    "delivery_time_max_s",
                ):
                    out[key] = "" if val is None else f"{float(val):.6f}"
                elif key == "distance_m":
                    out[key] = f"{float(val):.1f}"
                else:
                    out[key] = _fmt(val)
            writer.writerow(out)


def build_document(
    rows: list[dict[str, Any]],
    *,
    trials: int,
    seed: int,
    distances_m: list[float],
    environments: list[LinkEnvironment],
) -> dict[str, Any]:
    return {
        "data_kind": "simulated-model",
        "notice": (
            "SIMULATED MODEL OUTPUT — not field data. All delivery, RSSI, SNR and "
            "latency numbers are produced by simulation/link_model.py using the "
            "assumptions below. Replace with measured data imported through "
            "simulation/ingest_field_data.py."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": "simulation/link_model.py (log-distance path loss + shadow/attempt fading + LoRa airtime)",
        "lora_profile": LORA_PROFILE,
        "assumptions": {
            "tx_power_dbm": DEFAULT_TX_POWER_DBM,
            "tx_gain_dbi": DEFAULT_TX_GAIN_DBI,
            "rx_gain_dbi": DEFAULT_RX_GAIN_DBI,
            "tx_loss_db": DEFAULT_TX_LOSS_DB,
            "rx_loss_db": DEFAULT_RX_LOSS_DB,
            "attempts_max": DEFAULT_ATTEMPTS,
            "retry_gap_s": DEFAULT_RETRY_GAP_S,
            "sos_payload_bytes": DEFAULT_SOS_BYTES,
            "ack_payload_bytes": DEFAULT_ACK_BYTES,
            "relay_turnaround_s": DEFAULT_RELAY_TURNAROUND_S,
            "delay_definition": (
                "press -> relay ACK (RECEIVED_BY_RELAY) back at the dongle; excludes "
                "internet/backend forwarding"
            ),
        },
        "trials_per_point": trials,
        "seed": seed,
        "distances_m": distances_m,
        "environments": [
            {
                "key": e.key,
                "label": e.label,
                "path_loss_exponent": e.path_loss_exponent,
                "shadow_sigma_db": e.shadow_sigma_db,
                "clutter_loss_db": e.clutter_loss_db,
                "attempt_sigma_db": e.attempt_sigma_db,
                "description": e.description,
            }
            for e in environments
        ],
        "results": rows,
    }


def make_charts(rows: list[dict[str, Any]], fig_dir: Path, *, trials: int) -> list[Path]:
    plt = get_pyplot()
    written: list[Path] = []
    env_order = [e.key for e in ENVIRONMENTS.values()]
    env_labels = {e.key: e.label for e in ENVIRONMENTS.values()}
    distances = sorted({float(r["distance_m"]) for r in rows})
    xs = distances  # metres on a log axis

    def series(env_key: str, field: str) -> list[float | None]:
        by_d = {float(r["distance_m"]): r[field] for r in rows if r["environment"] == env_key}
        return [by_d.get(d) for d in distances]

    # ---- Chart 1: delivery probability vs distance -------------------------
    fig, ax = plt.subplots(figsize=(9.6, 4.4))
    style_axes(ax)
    for env_key in env_order:
        if not any(r["environment"] == env_key for r in rows):
            continue
        ys = [100.0 * y if y is not None else float("nan") for y in series(env_key, "delivery_probability")]
        ys_single = [
            100.0 * y if y is not None else float("nan")
            for y in series(env_key, "single_attempt_probability")
        ]
        ax.plot(
            xs,
            ys,
            color=ENV_COLORS[env_key],
            marker=ENV_MARKERS[env_key],
            linewidth=2.2,
            markersize=7,
            label=f"{env_labels[env_key]} — up to 3 attempts",
        )
        ax.plot(
            xs,
            ys_single,
            color=ENV_COLORS[env_key],
            linestyle=":",
            linewidth=1.3,
            alpha=0.8,
            label=f"{env_labels[env_key]} — 1st attempt",
        )
    ax.set_xscale("log")
    ax.set_xticks(distances)
    ax.set_xticklabels([f"{d:g} m" for d in distances], fontsize=8.5)
    ax.xaxis.set_minor_locator(plt.NullLocator())
    ax.set_xlim(distances[0] * 0.8, distances[-1] * 1.25)
    ax.set_xlabel("Distance (log scale)")
    ax.set_ylabel("Delivery probability (%)")
    ax.set_ylim(-3, 105)
    ax.set_title(
        "SIMULATED MODEL: SOS delivery vs distance (433 MHz SF9, 20 dBm)",
        fontsize=11,
        fontweight="bold",
    )
    ax.legend(
        fontsize=7.2, loc="center left", bbox_to_anchor=(1.01, 0.5), framealpha=0.95, ncol=1
    )
    add_footer(fig, SIM_NOTICE + f"  {trials} trials/point.", y=-0.03)
    p = fig_dir / "sim_range_delivery.png"
    save_figure(fig, p)
    written.append(p)

    # ---- Chart 2: RSSI & SNR -----------------------------------------------
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 4.2))
    ax_rssi, ax_snr = axes
    style_axes(ax_rssi)
    style_axes(ax_snr)
    for env_key in env_order:
        if not any(r["environment"] == env_key for r in rows):
            continue
        rssi = series(env_key, "mean_rssi_dbm")
        ax_rssi.plot(
            xs, rssi, color=ENV_COLORS[env_key], marker=ENV_MARKERS[env_key],
            linewidth=2.0, markersize=6, label=env_labels[env_key],
        )
        snr = series(env_key, "mean_snr_db")
        ax_snr.plot(
            xs, snr, color=ENV_COLORS[env_key], marker=ENV_MARKERS[env_key],
            linewidth=2.0, markersize=6, label=env_labels[env_key],
        )
    sens = float(LORA_PROFILE["sensitivity_dbm"])
    ax_rssi.axhline(sens, color=PALETTE["vermilion"], linestyle="--", linewidth=1.2)
    ax_rssi.text(
        xs[0] * 1.05, sens + 3.0, f"SX1262 sensitivity {sens:.0f} dBm (SF9/BW125)",
        color=PALETTE["vermilion"], fontsize=7.5,
    )
    for ax, title, ylabel in (
        (ax_rssi, "Mean first-attempt RSSI", "RSSI (dBm)"),
        (ax_snr, "Mean first-attempt SNR", "SNR (dB)"),
    ):
        ax.set_xscale("log")
        ax.set_xticks(distances)
        ax.set_xticklabels([f"{d:g} m" for d in distances], fontsize=7.5)
        ax.xaxis.set_minor_locator(plt.NullLocator())
        ax.set_xlim(distances[0] * 0.8, distances[-1] * 1.25)
        ax.set_xlabel("Distance (log scale)")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=10.5, fontweight="bold")
    ax_rssi.legend(fontsize=7.2, loc="upper right", framealpha=0.95)
    fig.suptitle(
        "SIMULATED MODEL: link budget across environments — not field data",
        fontsize=11.5, fontweight="bold", color=PALETTE["ink"],
    )
    add_footer(fig, SIM_NOTICE, y=-0.03)
    fig.tight_layout()
    p = fig_dir / "sim_range_link_budget.png"
    save_figure(fig, p)
    written.append(p)

    # ---- Chart 3: ACK latency ----------------------------------------------
    fig, ax = plt.subplots(figsize=(7.8, 4.0))
    style_axes(ax)
    for env_key in env_order:
        if not any(r["environment"] == env_key for r in rows):
            continue
        med = [y if y is not None else float("nan") for y in series(env_key, "delivery_time_median_s")]
        p95 = [y if y is not None else float("nan") for y in series(env_key, "delivery_time_p95_s")]
        ax.plot(
            xs, med, color=ENV_COLORS[env_key], marker=ENV_MARKERS[env_key],
            linewidth=2.0, markersize=6, label=f"{env_labels[env_key]} — median",
        )
        ax.plot(
            xs, p95, color=ENV_COLORS[env_key], linestyle="--", linewidth=1.2, alpha=0.8,
            label=f"{env_labels[env_key]} — p95",
        )
    ax.set_xscale("log")
    ax.set_xticks(distances)
    ax.set_xticklabels([f"{d:g} m" for d in distances], fontsize=8.5)
    ax.xaxis.set_minor_locator(plt.NullLocator())
    ax.set_xlim(distances[0] * 0.8, distances[-1] * 1.25)
    ax.set_xlabel("Distance (log scale)")
    ax.set_ylabel("Press to relay ACK (s)")
    ax.set_title(
        "SIMULATED MODEL: delivery latency (delivered trials) — not field data",
        fontsize=11, fontweight="bold",
    )
    ax.legend(fontsize=7.2, loc="upper left", framealpha=0.95)
    add_footer(fig, SIM_NOTICE, y=-0.02)
    p = fig_dir / "sim_range_latency.png"
    save_figure(fig, p)
    written.append(p)

    return written


def print_table(rows: list[dict[str, Any]]) -> None:
    header = (
        "| Environment | Distance | Mean RSSI | Mean SNR | 1st-try | <=3 tries | "
        "Median ACK | p95 ACK |"
    )
    sep = "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    print("\n" + header)
    print(sep)
    for r in rows:
        def lat(key: str) -> str:
            v = r.get(key)
            return "—" if v is None else f"{v:.2f} s"
        print(
            f"| {r['environment_label']} | {r['distance_m']:.0f} m | "
            f"{r['mean_rssi_dbm']:.1f} dBm | {r['mean_snr_db']:.1f} dB | "
            f"{100 * r['single_attempt_probability']:.1f}% | "
            f"{100 * r['delivery_probability']:.1f}% | "
            f"{lat('delivery_time_median_s')} | {lat('delivery_time_p95_s')} |"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LIGHTINGALE simulated range sweep")
    parser.add_argument("--trials", type=int, default=250, help="Monte Carlo trials per (env, distance)")
    parser.add_argument("--seed", type=int, default=20260723)
    parser.add_argument("--out-dir", default=str(ROOT / "simulation" / "results"))
    parser.add_argument("--fig-dir", default=str(ROOT / "docs" / "figures"))
    parser.add_argument("--no-charts", action="store_true")
    parser.add_argument("--distances", default=",".join(str(d) for d in DISTANCES_M))
    args = parser.parse_args(argv)

    if args.trials <= 0:
        parser.error("--trials must be > 0")
    distances = [float(x) for x in args.distances.split(",") if x.strip()]
    out_dir = Path(args.out_dir)
    fig_dir = Path(args.fig_dir)

    envs = list(ENVIRONMENTS.values())
    rows = sweep_range(distances, envs, trials=args.trials, seed=args.seed)

    write_csv(out_dir / "range_results.csv", rows)
    doc = build_document(rows, trials=args.trials, seed=args.seed, distances_m=distances, environments=envs)
    (out_dir / "range_results.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("LIGHTINGALE simulated range sweep — SIMULATED MODEL, NOT FIELD DATA")
    print(f"trials/point={args.trials} seed={args.seed} distances={[int(d) for d in distances]}")
    print_table(rows)
    print(f"\nWrote {out_dir / 'range_results.csv'}")
    print(f"Wrote {out_dir / 'range_results.json'}")

    if not args.no_charts:
        charts = make_charts(rows, fig_dir, trials=args.trials)
        for c in charts:
            print(f"Wrote {c} (simulated model)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
