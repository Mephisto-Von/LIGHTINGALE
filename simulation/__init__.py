"""LIGHTINGALE simulation and field-data tooling.

Everything produced by ``run_range_tests.py`` and ``mesh_sim.py`` is a
**model estimate** (clearly labelled ``simulated-model`` in every output).
Real measurements collected during a field test are imported with
``ingest_field_data.py`` and never mixed silently with simulator output.
"""

from .link_model import (
    LinkEnvironment,
    ENVIRONMENTS,
    LORA_PROFILE,
    airtime_seconds,
    fspl_db,
    noise_floor_dbm,
    path_loss_db,
    received_power_dbm,
    simulate_link,
    snr_db_for_power,
    sweep_environments,
    sweep_range,
)

__all__ = [
    "LinkEnvironment",
    "ENVIRONMENTS",
    "LORA_PROFILE",
    "airtime_seconds",
    "fspl_db",
    "noise_floor_dbm",
    "path_loss_db",
    "received_power_dbm",
    "simulate_link",
    "snr_db_for_power",
    "sweep_environments",
    "sweep_range",
]
