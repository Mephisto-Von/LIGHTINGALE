#!/usr/bin/env python3
"""LIGHTINGALE multi-relay coverage + backhaul model (SIMULATED, not field data).

A 20 km x 20 km desert area, SOS presses placed uniformly in space and time
over 24 hours. Each relay is evaluated with the same link model as
``link_model.py``. A press is delivered when at least one relay decodes one of
the up-to-3 SOS attempts; the earliest delivering relay sets the latency.
Backhaul is either always up or an alternating renewal process (mean up /
down times), with store-and-forward at the relay (frames wait in NVS until
the uplink returns, then flush when Wi-Fi reconnects).

Outputs ``simulation/results/mesh_results.csv|json`` and
``docs/figures/sim_mesh_delivery.png`` — every result is marked
``simulated-model``.

Usage:
    python simulation/mesh_sim.py
    python simulation/mesh_sim.py --events 4000 --seed 7
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from simulation.charts import (  # noqa: E402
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
    ENVIRONMENTS,
    LORA_PROFILE,
    airtime_seconds,
    received_power_dbm,
)

AREA_KM = 20.0
HORIZON_S = 24 * 3600.0
BACKEND_POST_S = 1.0  # API + SQLite + WebSocket hop (assumption, not measured)
BACKHAUL_MEAN_UP_S = 110 * 60.0
BACKHAUL_MEAN_DOWN_S = 14 * 60.0
FLUSH_MAX_WAIT_S = 10.0  # Wi-Fi reconnect detection + NVS flush (firmware retries every 10 s)

_FIVE_RELAYS_KM: list[tuple[float, float]] = [
    (0.0, 0.0),
    (-6.0, -6.0),
    (6.0, -6.0),
    (-6.0, 6.0),
    (6.0, 6.0),
]

SCENARIOS: list[dict[str, Any]] = [
    {
        "key": "no_relay",
        "label": "No relay (phone only)",
        "relays_km": [],
        "environment": "open_desert",
        "outages": False,
    },
    {
        "key": "one_relay_scrub",
        "label": "1 relay at centre",
        "relays_km": [(0.0, 0.0)],
        "environment": "scrub_dunes",
        "outages": False,
    },
    {
        "key": "two_relays_scrub",
        "label": "2 relays (E-W)",
        "relays_km": [(-4.5, 0.0), (4.5, 0.0)],
        "environment": "scrub_dunes",
        "outages": False,
    },
    {
        "key": "five_relays_scrub",
        "label": "5 relays",
        "relays_km": list(_FIVE_RELAYS_KM),
        "environment": "scrub_dunes",
        "outages": False,
    },
    {
        "key": "five_relays_open",
        "label": "5 relays (open desert)",
        "relays_km": list(_FIVE_RELAYS_KM),
        "environment": "open_desert",
        "outages": False,
    },
    {
        "key": "five_relays_outages",
        "label": "5 relays + uplink outages",
        "relays_km": list(_FIVE_RELAYS_KM),
        "environment": "scrub_dunes",
        "outages": True,
    },
]

CSV_FIELDS: list[str] = [
    "data_kind",
    "scenario",
    "label",
    "environment",
    "relays",
    "events",
    "delivered_events",
    "delivery_ratio",
    "median_latency_s",
    "p95_latency_s",
    "mean_latency_s",
    "median_radio_ack_s",
    "mean_receivers",
    "duplicate_share",
    "backhaul_uptime_measured",
    "seed",
]


def _percentile(ordered: list[float], q: float) -> float:
    if not ordered:
        raise ValueError("empty")
    idx = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return float(ordered[idx])


def build_down_intervals(
    rng: random.Random, horizon_s: float, mean_up_s: float, mean_down_s: float
) -> list[tuple[float, float]]:
    """Alternating-renewal backhaul outages over ``[0, horizon_s]``."""

    if mean_up_s <= 0 or mean_down_s <= 0:
        raise ValueError("mean up/down times must be > 0")
    downs: list[tuple[float, float]] = []
    t = min(horizon_s, rng.expovariate(1.0 / mean_up_s))
    while t < horizon_s:
        down_len = rng.expovariate(1.0 / mean_down_s)
        downs.append((t, t + down_len))
        t += down_len + rng.expovariate(1.0 / mean_up_s)
    return downs


def time_to_next_up(t: float, downs: list[tuple[float, float]]) -> float:
    """0 if the uplink is up at ``t``, else seconds until it comes back."""

    for start, end in downs:
        if start <= t < end:
            return end - t
        if start > t:
            break
    return 0.0


def simulate_scenario(
    scenario: dict[str, Any],
    *,
    events: int = 1500,
    seed: int = 20260723,
    area_km: float = AREA_KM,
    horizon_s: float = HORIZON_S,
    attempts: int = DEFAULT_ATTEMPTS,
    sos_bytes: int = DEFAULT_SOS_BYTES,
    ack_bytes: int = DEFAULT_ACK_BYTES,
) -> dict[str, Any]:
    """Simulate one scenario and return its summary row."""

    if events <= 0:
        raise ValueError("events must be > 0")
    env = ENVIRONMENTS[scenario["environment"]]
    relays: list[tuple[float, float]] = [(float(x), float(y)) for x, y in scenario["relays_km"]]
    outages: bool = bool(scenario.get("outages", False))
    rng = random.Random(seed)

    sos_air = airtime_seconds(
        sos_bytes,
        spreading_factor=LORA_PROFILE["spreading_factor"],
        bandwidth_khz=LORA_PROFILE["bandwidth_khz"],
        coding_rate_denominator=LORA_PROFILE["coding_rate_denominator"],
        preamble_symbols=LORA_PROFILE["preamble_symbols"],
    )
    ack_air = airtime_seconds(
        ack_bytes,
        spreading_factor=LORA_PROFILE["spreading_factor"],
        bandwidth_khz=LORA_PROFILE["bandwidth_khz"],
        coding_rate_denominator=LORA_PROFILE["coding_rate_denominator"],
        preamble_symbols=LORA_PROFILE["preamble_symbols"],
    )
    base_radio_ack = sos_air + DEFAULT_RELAY_TURNAROUND_S + ack_air

    down_map: list[list[tuple[float, float]]] = []
    uptime_measured: float | None = None
    if outages and relays:
        down_map = [
            build_down_intervals(rng, horizon_s, BACKHAUL_MEAN_UP_S, BACKHAUL_MEAN_DOWN_S)
            for _ in relays
        ]
        down_total = sum(
            sum(max(0.0, min(end, horizon_s) - max(start, 0.0)) for start, end in downs)
            for downs in down_map
        )
        uptime_measured = 1.0 - down_total / (horizon_s * len(relays))
    elif relays:
        uptime_measured = 1.0

    delivered = 0
    latencies: list[float] = []
    radio_ack_latencies: list[float] = []
    receivers_total = 0
    extra_copies = 0

    for _ in range(events):
        t_event = rng.uniform(0.0, horizon_s)
        ex = rng.uniform(-area_km / 2.0, area_km / 2.0)
        ey = rng.uniform(-area_km / 2.0, area_km / 2.0)

        # Pre-draw link state for every relay: shadow once per site, per-attempt fade.
        relay_state: list[tuple[int, float, float]] = []  # (first_good_attempt or 0, rx_at_good, t_down)
        for ri, (rx_km, ry_km) in enumerate(relays):
            dist_m = math.hypot(ex - rx_km, ey - ry_km) * 1000.0
            shadow = rng.gauss(0.0, env.shadow_sigma_db)
            base_rx = received_power_dbm(
                dist_m,
                tx_power_dbm=DEFAULT_TX_POWER_DBM,
                tx_gain_dbi=DEFAULT_TX_GAIN_DBI,
                rx_gain_dbi=DEFAULT_RX_GAIN_DBI,
                tx_loss_db=DEFAULT_TX_LOSS_DB,
                rx_loss_db=DEFAULT_RX_LOSS_DB,
                exponent=env.path_loss_exponent,
                clutter_loss_db=env.clutter_loss_db,
                shadow_db=shadow,
            )
            good_attempt = 0
            good_rx = 0.0
            for attempt in range(1, attempts + 1):
                rx = base_rx + (0.0 if attempt == 1 else rng.gauss(0.0, env.attempt_sigma_db))
                if rx >= LORA_PROFILE["sensitivity_dbm"]:
                    good_attempt = attempt
                    good_rx = rx
                    break
            t_down = time_to_next_up(t_event, down_map[ri]) if (outages and good_attempt) else 0.0
            relay_state.append((good_attempt, good_rx, t_down))

        receiving = [(ri, ga, rx, td) for ri, (ga, rx, td) in enumerate(relay_state) if ga > 0]
        if not receiving:
            continue

        delivered += 1
        first_attempt = min(ga for _ri, ga, _rx, _td in receiving)
        first_receivers = [item for item in receiving if item[1] == first_attempt]
        receivers_total += len(first_receivers)
        extra_copies += max(0, len(first_receivers) - 1)

        radio_ack = (first_attempt - 1) * DEFAULT_RETRY_GAP_S + base_radio_ack
        radio_ack_latencies.append(radio_ack)

        e2e_candidates: list[float] = []
        for _ri, _ga, _rx, t_down in first_receivers:
            if t_down <= 0.0:
                e2e_candidates.append(radio_ack + BACKEND_POST_S)
            else:
                flush_wait = rng.uniform(0.0, FLUSH_MAX_WAIT_S)
                e2e_candidates.append(radio_ack + t_down + flush_wait + BACKEND_POST_S)
        latencies.append(min(e2e_candidates))

    lat_sorted = sorted(latencies)
    radio_sorted = sorted(radio_ack_latencies)
    row: dict[str, Any] = {
        "data_kind": "simulated-model",
        "scenario": scenario["key"],
        "label": scenario["label"],
        "environment": scenario["environment"],
        "relays": len(relays),
        "relay_positions_km": [[float(x), float(y)] for x, y in relays],
        "events": events,
        "delivered_events": delivered,
        "delivery_ratio": delivered / events,
        "median_latency_s": _percentile(lat_sorted, 0.50) if lat_sorted else None,
        "p95_latency_s": _percentile(lat_sorted, 0.95) if lat_sorted else None,
        "mean_latency_s": (sum(lat_sorted) / len(lat_sorted)) if lat_sorted else None,
        "median_radio_ack_s": _percentile(radio_sorted, 0.50) if radio_sorted else None,
        "mean_receivers": (receivers_total / delivered) if delivered else 0.0,
        "duplicate_share": (extra_copies / delivered) if delivered else 0.0,
        "backhaul_uptime_measured": uptime_measured,
        "seed": seed,
        "assumptions": {
            "area_km": area_km,
            "horizon_s": horizon_s,
            "attempts": attempts,
            "sos_airtime_s": sos_air,
            "ack_airtime_s": ack_air,
            "backend_post_s": BACKEND_POST_S,
            "backhaul_mean_up_s": BACKHAUL_MEAN_UP_S if outages else None,
            "backhaul_mean_down_s": BACKHAUL_MEAN_DOWN_S if outages else None,
            "flush_max_wait_s": FLUSH_MAX_WAIT_S if outages else 0.0,
        },
    }
    return row


def run_mesh_simulation(
    *, events: int = 1500, seed: int = 20260723, scenarios: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    scen = SCENARIOS if scenarios is None else scenarios
    rows: list[dict[str, Any]] = []
    for i, s in enumerate(scen):
        rows.append(simulate_scenario(s, events=events, seed=seed + i * 7919))
    return rows


def write_mesh_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            out: dict[str, Any] = {}
            for k in CSV_FIELDS:
                v = r.get(k)
                if k in (
                    "delivery_ratio", "median_latency_s", "p95_latency_s", "mean_latency_s",
                    "median_radio_ack_s", "mean_receivers", "duplicate_share",
                    "backhaul_uptime_measured",
                ):
                    out[k] = "" if v is None else f"{float(v):.6f}"
                else:
                    out[k] = v
            writer.writerow(out)


def make_charts(rows: list[dict[str, Any]], fig_dir: Path) -> Path:
    plt = get_pyplot()
    labels = [r["label"] for r in rows]
    ys = list(range(len(rows)))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.2, 4.6))
    style_axes(ax1, grid_axis="x")
    style_axes(ax2, grid_axis="x")
    labeled = False

    delivery_pct = [100.0 * r["delivery_ratio"] for r in rows]
    colors = [PALETTE["green"] if r["relays"] > 0 else PALETTE["vermilion"] for r in rows]
    bars = ax1.barh(ys, delivery_pct, color=colors, height=0.62)
    for y, r in zip(ys, rows):
        ax1.text(
            min(101.0, 100.0 * r["delivery_ratio"] + 1.5), y,
            f"{100.0 * r['delivery_ratio']:.1f}%  ({r['delivered_events']}/{r['events']})",
            va="center", fontsize=8, color=PALETTE["ink"],
        )
    ax1.set_yticks(ys)
    ax1.set_yticklabels(labels, fontsize=8.5)
    ax1.invert_yaxis()
    ax1.set_xlim(0, 118)
    ax1.set_xlabel("SOS events reaching the dashboard (%)")
    ax1.set_title("Delivery ratio (24 h, 20 x 20 km area)", fontsize=10.5, fontweight="bold")

    for y, r in zip(ys, rows):
        med = r["median_latency_s"]
        p95 = r["p95_latency_s"]
        if med is None:
            ax2.text(1.2, y, "no delivery (no relay)", va="center", fontsize=8, color=PALETTE["muted"])
            continue
        ax2.plot([med, p95], [y, y], color=PALETTE["muted"], linewidth=1.2, zorder=1)
        ax2.scatter(
            [med], [y], color=PALETTE["blue"], s=46, zorder=3,
            label="median" if not labeled else None,
        )
        ax2.scatter(
            [p95], [y], color=PALETTE["amber"], marker="D", s=40, zorder=3,
            label="p95" if not labeled else None,
        )
        labeled = True
        ax2.text(
            max(p95, med) * 1.25, y,
            f"{med:.1f} s / {p95:.0f} s" if p95 >= 10 else f"{med:.2f} s / {p95:.2f} s",
            va="center", fontsize=8, color=PALETTE["ink"],
        )
    ax2.set_xscale("log")
    ax2.set_yticks(ys)
    ax2.set_yticklabels([])
    ax2.invert_yaxis()
    ax2.set_xlabel("Press to dashboard (s, log scale) — delivered events")
    ax2.set_title("End-to-end latency: median and p95", fontsize=10.5, fontweight="bold")
    ax2.set_xlim(0.4, max(1e5, max((r["p95_latency_s"] or 1) for r in rows) * 8))
    if not any(r["median_latency_s"] is not None for r in rows):
        ax2.text(0.5, 0.5, "no delivered events", ha="center", va="center", transform=ax2.transAxes)
    else:
        ax2.legend(fontsize=8, loc="lower right", framealpha=0.95)

    fig.suptitle(
        "SIMULATED MODEL: multi-relay coverage and backhaul — not field data",
        fontsize=11.5, fontweight="bold", color=PALETTE["ink"],
    )
    fig.tight_layout()
    add_footer(fig, SIM_NOTICE, y=-0.03)
    out = fig_dir / "sim_mesh_delivery.png"
    save_figure(fig, out)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LIGHTINGALE multi-relay coverage model")
    parser.add_argument("--events", type=int, default=1500, help="SOS events per scenario")
    parser.add_argument("--seed", type=int, default=20260723)
    parser.add_argument("--out-dir", default=str(ROOT / "simulation" / "results"))
    parser.add_argument("--fig-dir", default=str(ROOT / "docs" / "figures"))
    parser.add_argument("--no-charts", action="store_true")
    args = parser.parse_args(argv)
    if args.events <= 0:
        parser.error("--events must be > 0")

    rows = run_mesh_simulation(events=args.events, seed=args.seed)
    out_dir = Path(args.out_dir)
    write_mesh_csv(out_dir / "mesh_results.csv", rows)
    doc = {
        "data_kind": "simulated-model",
        "notice": (
            "SIMULATED MODEL OUTPUT — not field data. Events are placed uniformly in a "
            "20 x 20 km area over 24 h and evaluated with simulation/link_model.py and an "
            "alternating-renewal backhaul outage model. See assumptions per scenario."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "events_per_scenario": args.events,
        "seed": args.seed,
        "results": rows,
    }
    (out_dir / "mesh_results.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("LIGHTINGALE mesh / coverage simulation — SIMULATED MODEL, NOT FIELD DATA")
    print(f"events/scenario={args.events} seed={args.seed}")
    print("\n| Scenario | Relays | Delivered | Delivery | Median e2e | p95 e2e | Dup share |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in rows:
        def fmt(v: float | None, unit: str = "s") -> str:
            return "—" if v is None else f"{v:.2f} {unit}" if v < 10 else f"{v:.1f} {unit}"
        print(
            f"| {r['label']} | {r['relays']} | {r['delivered_events']}/{r['events']} | "
            f"{100 * r['delivery_ratio']:.1f}% | {fmt(r['median_latency_s'])} | "
            f"{fmt(r['p95_latency_s'])} | {100 * r['duplicate_share']:.1f}% |"
        )
    print(f"\nWrote {out_dir / 'mesh_results.csv'}")
    print(f"Wrote {out_dir / 'mesh_results.json'}")
    if not args.no_charts:
        chart = make_charts(rows, Path(args.fig_dir))
        print(f"Wrote {chart} (simulated model)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
