"""LoRa 433 MHz link + airtime model for LIGHTINGALE.

ALL NUMBERS FROM THIS MODULE ARE SIMULATED MODEL OUTPUT, NOT FIELD DATA.

The model is deliberately small and transparent so its assumptions can be
checked against real measurements later:

* Free-space path loss at 433 MHz plus an excess loss term
  ``(n - 2) * 10 * log10(d / 1 m)`` (log-distance model) and an optional
  clutter loss for the environment.
* Shadow fading: per-trial normal variable with environment sigma (static
  variation while walking around a test site).
* Per-attempt fading: small independent normal term for retransmissions.
* A packet is decoded when received power >= the SX1262 sensitivity for the
  profile. Received SNR is reported relative to the thermal + receiver noise
  floor at 125 kHz (``SNR = Prx - noise_floor``, clamped to the SX1262's
  reported range) and is used for the table only; the decode decision uses the
  sensitivity floor.
* A press is "delivered" when one of up to ``attempts`` retransmissions
  (dongle firmware: 3 attempts, 6 s apart) succeeds. The reported delivery
  time is press -> relay ACK back at the dongle, built from the Semtech LoRa
  time-on-air formula: ``(attempt-1) * 6 s + SOS airtime + relay turnaround
  + ACK airtime``. It does not include internet/back-end forwarding (see
  ``mesh_sim.py`` for end-to-end to the dashboard).

Defaults describe a 20 dBm SX1262 with a 2 dBi antenna on each end, 1.5 dB of
feed/connector loss per side, 433.0 MHz, 125 kHz bandwidth, SF9, CR 4/5,
8-symbol preamble, CRC on, explicit header. Field results imported with
``ingest_field_data.py`` should be used to replace these assumptions; the
environment exponents/sigmas here are engineering estimates, not measured
values.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Sequence

# --------------------------------------------------------------------------- #
# Profile constants (keep in sync with lg_protocol/constants.py LORA_PROFILE)
# --------------------------------------------------------------------------- #

LORA_PROFILE: dict[str, Any] = {
    "frequency_mhz": 433.0,
    "bandwidth_khz": 125.0,
    "spreading_factor": 9,
    "coding_rate": "4/5",
    "coding_rate_denominator": 5,
    "sync_word": 0x12,
    "tx_power_dbm": 20.0,
    "preamble_symbols": 8,
    "crc": True,
    "explicit_header": True,
    "sensitivity_dbm": -129.0,  # SX1262 datasheet typical, SF9 / BW125 / CR4/5
    "noise_figure_db": 6.0,
}

# Link-budget assumptions (model inputs, not measurements).
DEFAULT_TX_POWER_DBM = 20.0
DEFAULT_TX_GAIN_DBI = 2.0
DEFAULT_RX_GAIN_DBI = 2.0
DEFAULT_TX_LOSS_DB = 1.5
DEFAULT_RX_LOSS_DB = 1.5

DEFAULT_ATTEMPTS = 3
DEFAULT_RETRY_GAP_S = 6.0
DEFAULT_SOS_BYTES = 49  # max SOS frame: 24 header + 21 text + 4 MIC
DEFAULT_ACK_BYTES = 18
DEFAULT_RELAY_TURNAROUND_S = 0.15

# Signal-to-noise reporting clamp (SX1262 LoRa SNR output range is about -20..+10 dB).
SNR_FLOOR_DB = -20.0
SNR_CEILING_DB = 10.0


@dataclass(frozen=True)
class LinkEnvironment:
    """Model parameters for one terrain / deployment environment."""

    key: str
    label: str
    path_loss_exponent: float
    shadow_sigma_db: float
    clutter_loss_db: float = 0.0
    attempt_sigma_db: float = 2.5
    description: str = ""


ENVIRONMENTS: dict[str, LinkEnvironment] = {
    "open_desert": LinkEnvironment(
        key="open_desert",
        label="Open desert (flat, line-of-sight)",
        path_loss_exponent=2.5,
        shadow_sigma_db=3.5,
        clutter_loss_db=1.0,
        attempt_sigma_db=2.0,
        description=(
            "Flat desert with clear line of sight, relay antenna on a 2-3 m mast; "
            "assumed exponent 2.5 (slightly above free space) and 1 dB clutter."
        ),
    ),
    "scrub_dunes": LinkEnvironment(
        key="scrub_dunes",
        label="Scrub / low dunes",
        path_loss_exponent=2.9,
        shadow_sigma_db=5.0,
        clutter_loss_db=4.0,
        attempt_sigma_db=2.5,
        description=(
            "Low dunes, bushes and uneven ground; assumed exponent 2.9 and 4 dB clutter."
        ),
    ),
    "village_walls": LinkEnvironment(
        key="village_walls",
        label="Village / walls / rubble",
        path_loss_exponent=3.4,
        shadow_sigma_db=6.0,
        clutter_loss_db=8.0,
        attempt_sigma_db=3.0,
        description=(
            "Mud-brick walls, rubble and near-ground handheld position; assumed "
            "exponent 3.4 and 8 dB clutter. This is the stressed case."
        ),
    ),
}

DISTANCES_M: tuple[int, ...] = (100, 500, 1000, 2000, 5000)


# --------------------------------------------------------------------------- #
# Pure link-budget functions
# --------------------------------------------------------------------------- #


def fspl_db(distance_m: float, freq_mhz: float = 433.0) -> float:
    """Free-space path loss in dB (distance in metres, frequency in MHz)."""

    if distance_m <= 0:
        raise ValueError("distance_m must be > 0")
    if freq_mhz <= 0:
        raise ValueError("freq_mhz must be > 0")
    return 20.0 * math.log10(distance_m) + 20.0 * math.log10(freq_mhz) - 27.56


def path_loss_db(
    distance_m: float,
    *,
    freq_mhz: float = 433.0,
    exponent: float = 2.0,
    clutter_loss_db: float = 0.0,
    d0_m: float = 1.0,
) -> float:
    """Log-distance path loss relative to ``d0_m`` plus environment clutter."""

    if distance_m <= 0 or d0_m <= 0:
        raise ValueError("distance_m and d0_m must be > 0")
    if exponent < 2.0:
        raise ValueError("path-loss exponent must be >= 2.0 (cannot beat free space)")
    return (
        fspl_db(d0_m, freq_mhz)
        + 10.0 * exponent * math.log10(distance_m / d0_m)
        + clutter_loss_db
    )


def received_power_dbm(
    distance_m: float,
    *,
    tx_power_dbm: float = DEFAULT_TX_POWER_DBM,
    tx_gain_dbi: float = DEFAULT_TX_GAIN_DBI,
    rx_gain_dbi: float = DEFAULT_RX_GAIN_DBI,
    tx_loss_db: float = DEFAULT_TX_LOSS_DB,
    rx_loss_db: float = DEFAULT_RX_LOSS_DB,
    exponent: float = 2.0,
    clutter_loss_db: float = 0.0,
    shadow_db: float = 0.0,
    freq_mhz: float = 433.0,
) -> float:
    """First-attempt received power estimate in dBm."""

    pl = path_loss_db(
        distance_m, freq_mhz=freq_mhz, exponent=exponent, clutter_loss_db=clutter_loss_db
    )
    return (
        tx_power_dbm
        + tx_gain_dbi
        + rx_gain_dbi
        - tx_loss_db
        - rx_loss_db
        + shadow_db
        - pl
    )


def noise_floor_dbm(
    bandwidth_khz: float = 125.0, noise_figure_db: float = 6.0, temperature_k: float = 290.0
) -> float:
    """Receiver noise floor: kTB + NF for the given channel bandwidth."""

    if bandwidth_khz <= 0:
        raise ValueError("bandwidth_khz must be > 0")
    thermal_dbm_per_hz = -174.0 + 10.0 * math.log10(temperature_k / 290.0)
    return thermal_dbm_per_hz + 10.0 * math.log10(bandwidth_khz * 1000.0) + noise_figure_db


def snr_db_for_power(
    rx_dbm: float,
    *,
    bandwidth_khz: float = 125.0,
    noise_figure_db: float = 6.0,
    floor_db: float = SNR_FLOOR_DB,
    ceiling_db: float = SNR_CEILING_DB,
) -> float:
    """Reported LoRa SNR estimate (signal power minus noise floor), clamped."""

    snr = rx_dbm - noise_floor_dbm(bandwidth_khz, noise_figure_db)
    return max(floor_db, min(ceiling_db, snr))


def link_margin_db(rx_dbm: float, sensitivity_dbm: float = LORA_PROFILE["sensitivity_dbm"]) -> float:
    """Margin above receiver sensitivity (positive = closes the link)."""

    return rx_dbm - sensitivity_dbm


# --------------------------------------------------------------------------- #
# LoRa time on air (Semtech AN1200.13 formula)
# --------------------------------------------------------------------------- #


def airtime_seconds(
    payload_len: int,
    *,
    spreading_factor: int = 9,
    bandwidth_khz: float = 125.0,
    coding_rate_denominator: int = 5,
    preamble_symbols: int = 8,
    crc: bool = True,
    explicit_header: bool = True,
    low_data_rate_optimize: bool | None = None,
) -> float:
    """LoRa packet time on air in seconds (preamble + payload, no CAD etc.)."""

    if not 1 <= payload_len <= 255:
        raise ValueError("payload_len must be 1..255 bytes")
    if not 5 <= spreading_factor <= 12:
        raise ValueError("spreading_factor must be 5..12")
    if coding_rate_denominator not in (5, 6, 7, 8):
        raise ValueError("coding_rate_denominator must be 5..8 (4/5..4/8)")
    if bandwidth_khz <= 0:
        raise ValueError("bandwidth_khz must be > 0")
    if preamble_symbols < 0:
        raise ValueError("preamble_symbols must be >= 0")

    symbol_s = (2**spreading_factor) / (bandwidth_khz * 1000.0)
    if low_data_rate_optimize is None:
        # Semtech recommends LDRO when symbol time > 16 ms (SF11/SF12 at BW125).
        ldro = 1 if (symbol_s > 0.016 and spreading_factor >= 11) else 0
    else:
        ldro = 1 if low_data_rate_optimize else 0

    header_bits = 0 if explicit_header else 20
    crc_bits = 16 if crc else 0
    numerator = 8 * payload_len - 4 * spreading_factor + 28 + crc_bits - header_bits
    denominator = 4 * (spreading_factor - 2 * ldro)
    payload_symbols = 8 + max(
        math.ceil(numerator / denominator) * coding_rate_denominator, 0
    )
    preamble_time = (preamble_symbols + 4.25) * symbol_s
    payload_time = payload_symbols * symbol_s
    return preamble_time + payload_time


# --------------------------------------------------------------------------- #
# Monte Carlo link trial
# --------------------------------------------------------------------------- #


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("empty sequence")
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be in [0, 1]")
    idx = min(len(sorted_values) - 1, max(0, math.ceil(q * len(sorted_values)) - 1))
    return float(sorted_values[idx])


def _latency_stats(latencies: Sequence[float]) -> dict[str, float | None]:
    if not latencies:
        return {"mean": None, "median": None, "p95": None, "min": None, "max": None}
    ordered = sorted(latencies)
    return {
        "mean": sum(ordered) / len(ordered),
        "median": _percentile(ordered, 0.50),
        "p95": _percentile(ordered, 0.95),
        "min": float(ordered[0]),
        "max": float(ordered[-1]),
    }


def simulate_link(
    distance_m: float,
    environment: LinkEnvironment | str,
    *,
    trials: int = 250,
    attempts: int = DEFAULT_ATTEMPTS,
    retry_gap_s: float = DEFAULT_RETRY_GAP_S,
    sos_payload_bytes: int = DEFAULT_SOS_BYTES,
    ack_payload_bytes: int = DEFAULT_ACK_BYTES,
    relay_turnaround_s: float = DEFAULT_RELAY_TURNAROUND_S,
    seed: int = 1,
    sensitivity_dbm: float | None = None,
    tx_power_dbm: float = DEFAULT_TX_POWER_DBM,
    tx_gain_dbi: float = DEFAULT_TX_GAIN_DBI,
    rx_gain_dbi: float = DEFAULT_RX_GAIN_DBI,
    tx_loss_db: float = DEFAULT_TX_LOSS_DB,
    rx_loss_db: float = DEFAULT_RX_LOSS_DB,
    freq_mhz: float = LORA_PROFILE["frequency_mhz"],
    bandwidth_khz: float = LORA_PROFILE["bandwidth_khz"],
    spreading_factor: int = LORA_PROFILE["spreading_factor"],
    coding_rate_denominator: int = LORA_PROFILE["coding_rate_denominator"],
    noise_figure_db: float = LORA_PROFILE["noise_figure_db"],
) -> dict[str, Any]:
    """Monte Carlo one TRIAL = one SOS press at ``distance_m``.

    Each press: draw the site shadow fade once, then up to ``attempts``
    retransmissions each with an independent small fade. A trial is delivered
    at the first attempt whose received power reaches ``sensitivity_dbm``.
    """

    if distance_m <= 0:
        raise ValueError("distance_m must be > 0")
    if trials <= 0:
        raise ValueError("trials must be > 0")
    if attempts <= 0:
        raise ValueError("attempts must be > 0")
    if isinstance(environment, str):
        environment = ENVIRONMENTS[environment]
    sens = float(LORA_PROFILE["sensitivity_dbm"] if sensitivity_dbm is None else sensitivity_dbm)

    sos_air = airtime_seconds(
        sos_payload_bytes,
        spreading_factor=spreading_factor,
        bandwidth_khz=bandwidth_khz,
        coding_rate_denominator=coding_rate_denominator,
        preamble_symbols=LORA_PROFILE["preamble_symbols"],
        crc=LORA_PROFILE["crc"],
        explicit_header=LORA_PROFILE["explicit_header"],
    )
    ack_air = airtime_seconds(
        ack_payload_bytes,
        spreading_factor=spreading_factor,
        bandwidth_khz=bandwidth_khz,
        coding_rate_denominator=coding_rate_denominator,
        preamble_symbols=LORA_PROFILE["preamble_symbols"],
        crc=LORA_PROFILE["crc"],
        explicit_header=LORA_PROFILE["explicit_header"],
    )

    rng = random.Random(seed)
    first_rx: list[float] = []
    first_snr: list[float] = []
    delivered_rx: list[float] = []
    latencies: list[float] = []
    latency_by_attempt: dict[int, int] = {a: 0 for a in range(1, attempts + 1)}
    failed = 0

    for _ in range(trials):
        shadow = rng.gauss(0.0, environment.shadow_sigma_db)
        base_rx = received_power_dbm(
            distance_m,
            tx_power_dbm=tx_power_dbm,
            tx_gain_dbi=tx_gain_dbi,
            rx_gain_dbi=rx_gain_dbi,
            tx_loss_db=tx_loss_db,
            rx_loss_db=rx_loss_db,
            exponent=environment.path_loss_exponent,
            clutter_loss_db=environment.clutter_loss_db,
            shadow_db=shadow,
            freq_mhz=freq_mhz,
        )
        success_attempt = 0
        success_rx = 0.0
        for attempt in range(1, attempts + 1):
            rx = base_rx + (0.0 if attempt == 1 else rng.gauss(0.0, environment.attempt_sigma_db))
            # attempt 1 uses the shadowed base exactly; later attempts resample only
            # the small attempt fade around it. To keep attempt 1 statistics equal
            # to the shadowed base, add zero noise there.
            if attempt == 1:
                first_rx.append(rx)
                first_snr.append(snr_db_for_power(rx, bandwidth_khz=bandwidth_khz, noise_figure_db=noise_figure_db))
            if rx >= sens:
                success_attempt = attempt
                success_rx = rx
                break
        if success_attempt:
            latency = (
                (success_attempt - 1) * retry_gap_s
                + sos_air
                + relay_turnaround_s
                + ack_air
            )
            latencies.append(latency)
            delivered_rx.append(success_rx)
            latency_by_attempt[success_attempt] += 1
        else:
            failed += 1

    delivered = len(latencies)
    st = _latency_stats(latencies)
    mean_first_rx = sum(first_rx) / len(first_rx)
    mean_first_snr = sum(first_snr) / len(first_snr)
    single_attempt_delivered = latency_by_attempt.get(1, 0)

    row: dict[str, Any] = {
        "data_kind": "simulated-model",
        "environment": environment.key,
        "environment_label": environment.label,
        "distance_m": float(distance_m),
        "trials": trials,
        "attempts_max": attempts,
        "delivered_trials": delivered,
        "delivery_probability": delivered / trials,
        "single_attempt_probability": single_attempt_delivered / trials,
        "mean_rssi_dbm": mean_first_rx,
        "mean_snr_db": mean_first_snr,
        "mean_margin_db": mean_first_rx - sens,
        "sensitivity_dbm": sens,
        "delivered_rssi_mean_dbm": (sum(delivered_rx) / len(delivered_rx)) if delivered_rx else None,
        "sos_airtime_s": sos_air,
        "ack_airtime_s": ack_air,
        "delivery_time_mean_s": st["mean"],
        "delivery_time_median_s": st["median"],
        "delivery_time_p95_s": st["p95"],
        "delivery_time_min_s": st["min"],
        "delivery_time_max_s": st["max"],
        "latency_by_attempt": {str(k): v for k, v in latency_by_attempt.items()},
        "failed_trials": failed,
        "seed": seed,
        "environment_params": {
            "path_loss_exponent": environment.path_loss_exponent,
            "shadow_sigma_db": environment.shadow_sigma_db,
            "clutter_loss_db": environment.clutter_loss_db,
            "attempt_sigma_db": environment.attempt_sigma_db,
        },
    }
    return row


def sweep_range(
    distances_m: Iterable[float] = DISTANCES_M,
    environments: Iterable[LinkEnvironment | str] | None = None,
    *,
    trials: int = 250,
    seed: int = 20260723,
    **link_kwargs: Any,
) -> list[dict[str, Any]]:
    """Run ``simulate_link`` for every (environment, distance) pair."""

    envs = list(ENVIRONMENTS.values()) if environments is None else list(environments)
    distances = [float(d) for d in distances_m]
    rows: list[dict[str, Any]] = []
    for ei, env in enumerate(envs):
        env_key = env.key if isinstance(env, LinkEnvironment) else str(env)
        env_obj = ENVIRONMENTS[env_key] if isinstance(env, str) else env
        for di, dist in enumerate(distances):
            row = simulate_link(
                dist,
                env_obj,
                trials=trials,
                seed=seed + ei * 100_003 + di * 7_919,
                **link_kwargs,
            )
            rows.append(row)
    return rows


def sweep_environments(
    distances_m: Iterable[float] = DISTANCES_M,
    environments: Iterable[LinkEnvironment | str] | None = None,
    *,
    trials: int = 250,
    seed: int = 20260723,
    **link_kwargs: Any,
) -> list[dict[str, Any]]:
    """Alias of :func:`sweep_range` (both names are exported for convenience)."""

    return sweep_range(distances_m, environments, trials=trials, seed=seed, **link_kwargs)


def environment_as_dict(key: str) -> dict[str, Any]:
    """Serialise environment parameters for result metadata."""

    return asdict(ENVIRONMENTS[key])
