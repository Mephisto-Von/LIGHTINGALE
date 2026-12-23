"""Tests for the LIGHTINGALE simulation and field-data import tooling.

These tests verify the model implementation and labelling rules. They do NOT
claim any number is field-measured: simulator outputs are always
``data_kind=simulated-model`` and the field importer only accepts a real log.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lg_protocol import constants as proto  # noqa: E402
from simulation import ingest_field_data as ifd  # noqa: E402
from simulation import link_model as lm  # noqa: E402
from simulation import mesh_sim  # noqa: E402
from simulation import run_range_tests as rrt  # noqa: E402

LOG_FIELDS = [
    "timestamp",
    "site",
    "environment",
    "distance_m",
    "test_id",
    "delivered",
    "attempts",
    "rssi_dbm",
    "snr_db",
    "delivery_time_s",
    "operator",
    "notes",
]


def write_log(path: Path, rows: list[dict[str, object]], *, fields: list[str] | None = None) -> Path:
    keys = fields or LOG_FIELDS
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in keys})
    return path


def sample_rows() -> list[dict[str, object]]:
    return [
        # open_desert 500 m: 3 delivered out of 4
        {"timestamp": "2026-08-01T09:00:00+05:00", "site": "Site A", "environment": "open_desert",
         "distance_m": 500, "test_id": "T-500-1", "delivered": 1, "attempts": 1,
         "rssi_dbm": -92, "snr_db": 9, "delivery_time_s": 1.2, "operator": "op"},
        {"timestamp": "2026-08-01T09:01:00+05:00", "site": "Site A", "environment": "open_desert",
         "distance_m": 500, "test_id": "T-500-2", "delivered": 1, "attempts": 2,
         "rssi_dbm": -96, "snr_db": 7, "delivery_time_s": 1.5, "operator": "op"},
        {"timestamp": "2026-08-01T09:02:00+05:00", "site": "Site B", "environment": "open_desert",
         "distance_m": 500, "test_id": "T-500-3", "delivered": "yes", "attempts": 1,
         "rssi_dbm": -94, "snr_db": 8, "delivery_time_s": 1.3, "operator": "op"},
        {"timestamp": "2026-08-01T09:03:00+05:00", "site": "Site B", "environment": "open_desert",
         "distance_m": 500, "test_id": "T-500-4", "delivered": 0, "notes": "no ACK"},
        # scrub_dunes 2000 m: 1 delivered out of 2
        {"timestamp": "2026-08-01T10:00:00+05:00", "site": "Site C", "environment": "Scrub dunes",
         "distance_m": 2000, "test_id": "T-2000-1", "delivered": 1, "attempts": 3,
         "rssi_dbm": -118, "snr_db": -3, "delivery_time_s": 8.0, "operator": "op"},
        {"timestamp": "2026-08-01T10:01:00+05:00", "site": "Site C", "environment": "Scrub dunes",
         "distance_m": 2000, "test_id": "T-2000-2", "delivered": "no", "attempts": 3,
         "notes": "out of range attempt"},
    ]


# --------------------------------------------------------------------------- #
# Link model: physics helpers
# --------------------------------------------------------------------------- #


def test_fspl_matches_closed_form():
    c = 299_792_458.0
    for dist, freq in ((1.0, 433.0), (1000.0, 433.0), (5000.0, 868.0)):
        expected = 20.0 * math.log10(4.0 * math.pi * dist * freq * 1e6 / c)
        assert lm.fspl_db(dist, freq) == pytest.approx(expected, abs=0.05)
    with pytest.raises(ValueError):
        lm.fspl_db(0)


def test_path_loss_log_distance_and_constraints():
    fs = lm.fspl_db(1.0, 433.0)
    assert lm.path_loss_db(1000.0, exponent=2.0) == pytest.approx(fs + 60.0, abs=1e-9)
    assert lm.path_loss_db(1000.0, exponent=3.0, clutter_loss_db=4.0) == pytest.approx(
        fs + 90.0 + 4.0, abs=1e-9
    )
    with pytest.raises(ValueError):
        lm.path_loss_db(100.0, exponent=1.5)


def test_noise_floor_and_snr_clamp():
    # kTB + NF for 125 kHz, NF 6 dB -> -174 + 50.97 + 6 = -117.03 dBm
    assert lm.noise_floor_dbm(125.0, 6.0) == pytest.approx(-117.03, abs=0.05)
    assert lm.noise_floor_dbm(250.0, 6.0) == pytest.approx(lm.noise_floor_dbm(125.0, 6.0) + 3.01, abs=0.02)
    assert lm.snr_db_for_power(-200.0) == lm.SNR_FLOOR_DB
    assert lm.snr_db_for_power(0.0) == lm.SNR_CEILING_DB
    assert lm.snr_db_for_power(-110.0) == pytest.approx(-110.0 - lm.noise_floor_dbm(125.0, 6.0), abs=1e-6)
    with pytest.raises(ValueError):
        lm.noise_floor_dbm(0)


def test_received_power_link_budget():
    # 20 dBm + 2 dBi + 2 dBi - 1.5 dB - 1.5 dB = 21 dBm EIRP; FSPL(100 m, 433 MHz) ~ 65.17 dB
    rx = lm.received_power_dbm(100.0, exponent=2.0)
    assert rx == pytest.approx(21.0 - lm.fspl_db(100.0, 433.0), abs=1e-9)
    assert rx == pytest.approx(-44.2, abs=0.1)
    # more clutter and steeper exponent reduce power
    assert lm.received_power_dbm(1000.0, exponent=3.4, clutter_loss_db=8.0) < lm.received_power_dbm(
        1000.0, exponent=2.5, clutter_loss_db=1.0
    )
    # sensitivity margin sign
    assert lm.link_margin_db(-120.0) == pytest.approx(9.0, abs=1e-9)


def test_airtime_matches_semtech_worked_example():
    # Classic Semtech AN1200.13 example: SF7, BW125, CR 4/5, preamble 8,
    # explicit header, CRC on, 13-byte payload -> 46.336 ms.
    t = lm.airtime_seconds(
        13, spreading_factor=7, bandwidth_khz=125.0, coding_rate_denominator=5,
        preamble_symbols=8, crc=True, explicit_header=True,
    )
    assert t == pytest.approx(0.046336, abs=1e-5)


def test_airtime_profile_values_and_ordering():
    sos_air = lm.airtime_seconds(lm.DEFAULT_SOS_BYTES)
    ack_air = lm.airtime_seconds(lm.DEFAULT_ACK_BYTES)
    assert sos_air == pytest.approx(0.328704, abs=1e-5)  # SF9/BW125/CR4/5, 49 B
    assert ack_air == pytest.approx(0.185344, abs=1e-5)  # 18 B
    assert lm.airtime_seconds(50) > lm.airtime_seconds(20) > 0
    assert lm.airtime_seconds(49, spreading_factor=10) > sos_air
    assert lm.airtime_seconds(49, coding_rate_denominator=6) > sos_air
    assert lm.airtime_seconds(49, bandwidth_khz=250.0) < sos_air
    with pytest.raises(ValueError):
        lm.airtime_seconds(0)
    with pytest.raises(ValueError):
        lm.airtime_seconds(10, spreading_factor=4)
    with pytest.raises(ValueError):
        lm.airtime_seconds(10, coding_rate_denominator=4)


def test_airtime_ldro_default_for_sf11_sf12():
    # LDRO is auto-enabled at SF11/SF12 on BW125 (symbol time > 16 ms), which
    # increases the payload symbol count and therefore airtime.
    sf11_ldro = lm.airtime_seconds(20, spreading_factor=11, bandwidth_khz=125.0)
    sf11_no = lm.airtime_seconds(20, spreading_factor=11, bandwidth_khz=125.0, low_data_rate_optimize=False)
    assert sf11_ldro > sf11_no
    assert lm.airtime_seconds(20, spreading_factor=7, low_data_rate_optimize=False) == lm.airtime_seconds(
        20, spreading_factor=7, bandwidth_khz=125.0, low_data_rate_optimize=None
    )


def test_simulated_profile_constants_match_shared_protocol():
    assert lm.LORA_PROFILE["frequency_mhz"] == proto.LORA_PROFILE["frequency_mhz"] == 433.0
    assert lm.LORA_PROFILE["bandwidth_khz"] == proto.LORA_PROFILE["bandwidth_khz"] == 125.0
    assert lm.LORA_PROFILE["spreading_factor"] == proto.LORA_PROFILE["spreading_factor"] == 9
    assert lm.LORA_PROFILE["coding_rate_denominator"] == proto.LORA_PROFILE["coding_rate"] == 5
    assert lm.LORA_PROFILE["sync_word"] == proto.LORA_PROFILE["sync_word"] == 0x12
    assert lm.LORA_PROFILE["tx_power_dbm"] == proto.LORA_PROFILE["power_dbm"] == 20
    assert lm.LORA_PROFILE["preamble_symbols"] == proto.LORA_PROFILE["preamble_symbols"] == 8
    assert lm.LORA_PROFILE["crc"] == proto.LORA_PROFILE["crc"] is True
    assert lm.LORA_PROFILE["explicit_header"] == proto.LORA_PROFILE["header_explicit"] is True


def test_firmware_board_and_ble_constants_match_shared_protocol():
    board = (ROOT / "firmware" / "common" / "lg_board.h").read_text(encoding="utf-8")
    for snippet in (
        "c.frequency = 433.0f;",
        "c.bandwidth = 125.0f;",
        "c.spreadingFactor = 9;",
        "c.codingRate = 5;",
        "c.syncWord = 0x12;",
        "c.power = 20;",
        "c.preambleLength = 8;",
    ):
        assert snippet in board, f"lg_board.h out of sync with protocol: missing {snippet!r}"
    dongle = (ROOT / "firmware" / "dongle" / "src" / "main.cpp").read_text(encoding="utf-8")
    for uuid in (
        proto.BLE_SERVICE_UUID,
        proto.BLE_RX_CHAR_UUID,
        proto.BLE_TX_CHAR_UUID,
        proto.BLE_STATUS_CHAR_UUID,
    ):
        assert uuid in dongle, f"dongle firmware missing BLE UUID {uuid}"


# --------------------------------------------------------------------------- #
# Link model: Monte Carlo
# --------------------------------------------------------------------------- #


def test_simulate_link_is_deterministic_and_well_formed():
    a = lm.simulate_link(100, "open_desert", trials=60, seed=3)
    b = lm.simulate_link(100, "open_desert", trials=60, seed=3)
    assert a == b
    assert a["data_kind"] == "simulated-model"
    assert a["trials"] == 60 and a["attempts_max"] == 3
    assert a["delivered_trials"] == 60 and a["delivery_probability"] == 1.0
    assert sum(a["latency_by_attempt"].values()) == 60
    assert a["delivery_time_median_s"] >= a["sos_airtime_s"] + a["ack_airtime_s"]
    assert a["mean_margin_db"] == pytest.approx(a["mean_rssi_dbm"] - a["sensitivity_dbm"], abs=1e-9)
    assert a["mean_snr_db"] <= lm.SNR_CEILING_DB

    c = lm.simulate_link(100, "open_desert", trials=60, seed=4)
    assert c["mean_rssi_dbm"] != a["mean_rssi_dbm"]  # different seed -> different shadow draws


def test_simulate_link_total_failure_when_sensitivity_impossible():
    row = lm.simulate_link(100, "open_desert", trials=25, seed=1, sensitivity_dbm=50.0)
    assert row["delivered_trials"] == 0 and row["failed_trials"] == 25
    assert row["delivery_probability"] == 0.0
    assert row["delivery_time_mean_s"] is None and row["delivery_time_median_s"] is None
    assert row["delivery_time_p95_s"] is None
    assert all(v == 0 for v in row["latency_by_attempt"].values())


def test_retransmissions_improve_delivery_on_marginal_link():
    # At ~90 km open-desert the mean first-attempt power sits at sensitivity;
    # the firmware's 3 attempts should beat a single attempt.
    row = lm.simulate_link(90_000, "open_desert", trials=1200, seed=11)
    assert 0.2 < row["single_attempt_probability"] < 0.8
    assert row["delivery_probability"] > row["single_attempt_probability"] + 0.03
    assert sum(row["latency_by_attempt"].values()) == row["delivered_trials"]
    assert row["latency_by_attempt"]["2"] + row["latency_by_attempt"]["3"] > 0
    # Delivered latency on retries includes the 6 s retry gap.
    assert row["delivery_time_max_s"] >= 6.0 + row["sos_airtime_s"]
    # A single-attempt configuration cannot deliver more than the 3-attempt one.
    one = lm.simulate_link(90_000, "open_desert", trials=1200, seed=11, attempts=1)
    assert one["delivery_probability"] <= row["delivery_probability"]
    assert set(one["latency_by_attempt"]) == {"1"}


def test_sweep_range_covers_all_environments_and_distances():
    rows = lm.sweep_range(trials=20, seed=99)
    assert len(rows) == len(lm.ENVIRONMENTS) * len(lm.DISTANCES_M) == 15
    assert {r["environment"] for r in rows} == set(lm.ENVIRONMENTS)
    assert sorted({r["distance_m"] for r in rows}) == [100.0, 500.0, 1000.0, 2000.0, 5000.0]
    assert all(r["data_kind"] == "simulated-model" for r in rows)
    for r in rows:
        assert set(r["environment_params"]) == {
            "path_loss_exponent", "shadow_sigma_db", "clutter_loss_db", "attempt_sigma_db",
        }
        assert 0.0 <= r["single_attempt_probability"] <= r["delivery_probability"] <= 1.0
    assert lm.sweep_range(trials=20, seed=99) == rows
    assert lm.sweep_environments(trials=20, seed=99) == rows


def test_range_cli_writes_labelled_outputs_and_charts(tmp_path):
    out_dir, fig_dir = tmp_path / "out", tmp_path / "figs"
    rc = rrt.main([
        "--trials", "12", "--seed", "7", "--out-dir", str(out_dir), "--fig-dir", str(fig_dir),
    ])
    assert rc == 0
    doc = json.loads((out_dir / "range_results.json").read_text(encoding="utf-8"))
    assert doc["data_kind"] == "simulated-model"
    assert "not field data" in doc["notice"].lower() or "not field data" in doc["notice"]
    assert doc["trials_per_point"] == 12 and doc["seed"] == 7
    assert len(doc["results"]) == 15
    assert all(r["data_kind"] == "simulated-model" for r in doc["results"])
    with (out_dir / "range_results.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 15
    assert {r["data_kind"] for r in rows} == {"simulated-model"}
    for name in ("sim_range_delivery.png", "sim_range_link_budget.png", "sim_range_latency.png"):
        p = fig_dir / name
        assert p.is_file() and p.stat().st_size > 5000
        assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------------- #
# Mesh / coverage model
# --------------------------------------------------------------------------- #


def test_backhaul_outage_process_helpers():
    downs = mesh_sim.build_down_intervals(random.Random(3), 100_000.0, 5_000.0, 1_000.0)
    assert downs
    prev_end = 0.0
    for start, end in downs:
        assert end > start and start >= prev_end
        prev_end = end
    # before the first outage the link is up
    assert mesh_sim.time_to_next_up(0.0, downs) == 0.0
    start, end = downs[0]
    assert mesh_sim.time_to_next_up((start + end) / 2.0, downs) == pytest.approx((end - start) / 2.0)
    assert mesh_sim.time_to_next_up(end + 1e-6, downs) == 0.0
    assert mesh_sim.time_to_next_up(downs[-1][1] + 1.0, downs) == 0.0
    with pytest.raises(ValueError):
        mesh_sim.build_down_intervals(random.Random(1), 100.0, 0.0, 10.0)


def _scenario(key: str) -> dict:
    return next(s for s in mesh_sim.SCENARIOS if s["key"] == key)


def test_mesh_scenarios_behave_sensibly():
    none = mesh_sim.simulate_scenario(_scenario("no_relay"), events=200, seed=5)
    assert none["data_kind"] == "simulated-model"
    assert none["delivered_events"] == 0 and none["delivery_ratio"] == 0.0
    assert none["median_latency_s"] is None

    one = mesh_sim.simulate_scenario(_scenario("one_relay_scrub"), events=300, seed=5)
    assert 0 < one["delivered_events"] <= 300
    assert one["median_radio_ack_s"] >= one["assumptions"]["sos_airtime_s"] + 0.15 + one["assumptions"]["ack_airtime_s"] - 1e-9
    assert one["median_latency_s"] >= one["median_radio_ack_s"]
    assert one["p95_latency_s"] >= one["median_latency_s"]

    five = mesh_sim.simulate_scenario(_scenario("five_relays_scrub"), events=300, seed=5)
    assert five["delivery_ratio"] >= one["delivery_ratio"]
    assert five["mean_receivers"] >= 1.0
    assert five["duplicate_share"] >= 0.0

    open5 = mesh_sim.simulate_scenario(_scenario("five_relays_open"), events=200, seed=5)
    assert open5["delivery_ratio"] == 1.0
    assert open5["mean_receivers"] == pytest.approx(5.0)
    assert open5["duplicate_share"] == pytest.approx(4.0)

    outages = mesh_sim.simulate_scenario(_scenario("five_relays_outages"), events=300, seed=5)
    assert outages["delivered_events"] > 0
    assert outages["assumptions"]["backhaul_mean_down_s"] == mesh_sim.BACKHAUL_MEAN_DOWN_S
    assert 0.5 < outages["backhaul_uptime_measured"] < 1.0
    assert outages["median_latency_s"] > 0

    again = mesh_sim.simulate_scenario(_scenario("five_relays_outages"), events=300, seed=5)
    assert again == outages
    with pytest.raises(ValueError):
        mesh_sim.simulate_scenario(_scenario("no_relay"), events=0)


def test_mesh_cli_writes_labelled_outputs_and_chart(tmp_path):
    out_dir, fig_dir = tmp_path / "out", tmp_path / "figs"
    rc = mesh_sim.main([
        "--events", "80", "--seed", "3", "--out-dir", str(out_dir), "--fig-dir", str(fig_dir),
    ])
    assert rc == 0
    doc = json.loads((out_dir / "mesh_results.json").read_text(encoding="utf-8"))
    assert doc["data_kind"] == "simulated-model"
    assert "not field data" in doc["notice"].lower()
    assert len(doc["results"]) == len(mesh_sim.SCENARIOS) == 6
    assert all(r["data_kind"] == "simulated-model" for r in doc["results"])
    with (out_dir / "mesh_results.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 6 and {r["data_kind"] for r in rows} == {"simulated-model"}
    chart = fig_dir / "sim_mesh_delivery.png"
    assert chart.is_file() and chart.stat().st_size > 5000
    assert chart.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_committed_simulation_results_are_labelled_simulated():
    for name in ("range_results.json", "mesh_results.json"):
        doc = json.loads((ROOT / "simulation" / "results" / name).read_text(encoding="utf-8"))
        assert doc["data_kind"] == "simulated-model"
        assert "not field data" in doc["notice"].lower()
        assert doc["results"] and all(r["data_kind"] == "simulated-model" for r in doc["results"])
    for name in ("range_results.csv", "mesh_results.csv"):
        with (ROOT / "simulation" / "results" / name).open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert rows and {r["data_kind"] for r in rows} == {"simulated-model"}
    # No field results may exist until someone imports a real field log.
    assert not (ROOT / "simulation" / "results" / "field_results.json").exists()
    assert not (ROOT / "simulation" / "results" / "field_results.csv").exists()


# --------------------------------------------------------------------------- #
# Field-data importer
# --------------------------------------------------------------------------- #


def test_wilson_interval_known_values():
    lo, hi = ifd.wilson_interval(2, 3)
    assert lo == pytest.approx(0.2077, abs=0.002)
    assert hi == pytest.approx(0.9385, abs=0.002)
    lo0, hi0 = ifd.wilson_interval(0, 5)
    assert lo0 == 0.0 and 0.3 < hi0 < 0.7
    lo1, hi1 = ifd.wilson_interval(5, 5)
    assert hi1 == 1.0 and 0.3 < lo1 < 0.7
    with pytest.raises(ValueError):
        ifd.wilson_interval(6, 5)


def test_template_is_rejected_and_writes_nothing(tmp_path):
    template = ROOT / "simulation" / "field_data_template.csv"
    with pytest.raises(ifd.FieldDataError, match="no data rows"):
        ifd.read_field_rows(template)
    out_dir = tmp_path / "out"
    rc = ifd.main([str(template), "--out-dir", str(out_dir), "--no-charts"])
    assert rc == 2
    assert not (out_dir / "field_results.json").exists()
    assert not (out_dir / "field_results.csv").exists()


def test_import_aggregates_writes_and_compares_with_model(tmp_path):
    log = write_log(tmp_path / "field_log.csv", sample_rows())
    # Insert comment + blank lines like a hand-edited field sheet; they must be ignored.
    log.write_text(
        "# header comment\n\n" + log.read_text(encoding="utf-8") + "\n# trailing comment\n",
        encoding="utf-8",
    )
    model_path = ROOT / "simulation" / "results" / "range_results.json"
    model_before = hashlib.sha256(model_path.read_bytes()).hexdigest()
    out_dir = tmp_path / "out"

    doc = ifd.import_field_log(log, out_dir=out_dir, model_path=model_path, charts=False)

    assert doc["data_kind"] == "field-measured"
    assert "FIELD-MEASURED" in doc["notice"]
    assert doc["rows_imported"] == 6 and doc["non_empty_rows"] == 6
    assert doc["source_sha256"] == hashlib.sha256(log.read_bytes()).hexdigest()
    assert doc["warnings"] == []

    groups = {(g["environment"], g["distance_m"]): g for g in doc["groups"]}
    assert set(groups) == {("open_desert", 500.0), ("scrub_dunes", 2000.0)}

    g = groups[("open_desert", 500.0)]
    assert g["data_kind"] == "field-measured"
    assert g["trials"] == 4 and g["delivered"] == 3
    assert g["delivery_probability"] == pytest.approx(0.75)
    assert g["ci95_low"] < 0.75 < g["ci95_high"]
    assert g["rssi_samples"] == 3 and g["mean_rssi_dbm"] == pytest.approx(-94.0)
    assert g["snr_samples"] == 3 and g["mean_snr_db"] == pytest.approx(8.0)
    assert g["mean_attempts"] == pytest.approx(4.0 / 3.0)
    assert g["time_samples"] == 3
    assert g["delivery_time_mean_s"] == pytest.approx(4.0 / 3.0)
    assert g["delivery_time_median_s"] == pytest.approx(1.3)
    assert g["delivery_time_p95_s"] == pytest.approx(1.5)
    assert g["sites"] == "Site A; Site B"

    g2 = groups[("scrub_dunes", 2000.0)]
    assert g2["trials"] == 2 and g2["delivered"] == 1
    assert g2["delivery_time_median_s"] == pytest.approx(8.0)
    assert g2["mean_attempts"] == pytest.approx(3.0)  # undelivered press's attempts ignored

    # JSON + CSV outputs, clearly labelled.
    saved = json.loads((out_dir / "field_results.json").read_text(encoding="utf-8"))
    assert saved == doc
    with (out_dir / "field_results.csv").open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
    assert reader.fieldnames == ifd.CSV_FIELDS
    assert len(rows) == 2 and {r["data_kind"] for r in rows} == {"field-measured"}
    row = next(r for r in rows if r["environment"] == "open_desert")
    assert row["distance_m"] == "500.0" and row["trials"] == "4" and row["delivered"] == "3"
    assert row["delivery_probability"] == "0.750000"

    # Comparison against the simulated model uses matching env+distance only.
    comp = {(c["environment"], c["distance_m"]): c for c in doc["comparison_with_model"]}
    assert set(comp) >= {("open_desert", 500.0), ("scrub_dunes", 2000.0)}
    c = comp[("open_desert", 500.0)]
    assert c["model_data_kind"] == "simulated-model"
    assert c["field_delivery_probability"] == pytest.approx(0.75)
    assert c["model_delivery_probability"] is not None
    assert c["delivery_probability_delta_field_minus_model"] == pytest.approx(
        0.75 - c["model_delivery_probability"]
    )
    # The simulator results file must never be modified by importing field data.
    assert hashlib.sha256(model_path.read_bytes()).hexdigest() == model_before


def test_import_missing_latency_warns_and_counts_only_delivery(tmp_path):
    rows = [
        {"environment": "open_desert", "distance_m": 100, "delivered": 1, "attempts": 1},
        {"environment": "open_desert", "distance_m": 100, "delivered": 1, "delivery_time_s": 2.0},
    ]
    log = write_log(tmp_path / "log.csv", rows)
    doc = ifd.import_field_log(log, out_dir=tmp_path / "out", model_path=None, charts=False)
    g = doc["groups"][0]
    assert g["trials"] == 2 and g["delivered"] == 2 and g["time_samples"] == 1
    assert g["delivery_time_median_s"] == pytest.approx(2.0)
    assert any("missing delivery_time_s" in w for w in doc["warnings"])
    assert doc["comparison_with_model"] == []
    assert doc["model_compared"]["source"] is None


def test_import_rejects_bad_rows_with_all_errors_and_no_partial_output(tmp_path):
    rows = [
        {"environment": "open_desert", "distance_m": 500, "delivered": 1, "delivery_time_s": 1.0},
        {"environment": "", "distance_m": 500, "delivered": 1},
        {"environment": "open_desert", "distance_m": -5, "delivered": 1},
        {"environment": "open_desert", "distance_m": 500, "delivered": "maybe"},
        {"environment": "open_desert", "distance_m": 500, "delivered": 1, "rssi_dbm": 50},
        {"environment": "open_desert", "distance_m": 500, "delivered": 1, "attempts": 99},
        {"environment": "open_desert", "distance_m": 500, "delivered": 0, "delivery_time_s": -1},
    ]
    log = write_log(tmp_path / "bad.csv", rows)
    out_dir = tmp_path / "out"
    rc = ifd.main([str(log), "--out-dir", str(out_dir), "--no-charts"])
    assert rc == 2
    assert not out_dir.exists()

    with pytest.raises(ifd.FieldDataError) as exc:
        ifd.read_field_rows(log)
    assert len(exc.value.errors) == 6  # row 2 is the valid one
    joined = "\n".join(exc.value.errors)
    for needle in ("environment is empty", "distance_m must be", "delivered must be", "rssi_dbm", "attempts must be"):
        assert needle in joined


def test_import_rejects_missing_or_unknown_columns(tmp_path):
    missing = tmp_path / "missing.csv"
    missing.write_text("environment,distance_m\nopen_desert,100\n", encoding="utf-8")
    with pytest.raises(ifd.FieldDataError, match="missing required column"):
        ifd.read_field_rows(missing)

    unknown = write_log(
        tmp_path / "unknown.csv",
        [{"environment": "open_desert", "distance_m": 100, "delivered": 1}],
        fields=["environment", "distance_m", "delivered", "temperature_c"],
    )
    with pytest.raises(ifd.FieldDataError, match="unknown column"):
        ifd.read_field_rows(unknown)

    with pytest.raises(ifd.FieldDataError, match="not found"):
        ifd.read_field_rows(tmp_path / "nope.csv")


def test_import_cli_with_chart_and_console_summary(tmp_path, capsys):
    log = write_log(tmp_path / "field_log.csv", sample_rows())
    out_dir = tmp_path / "out"
    fig_dir = tmp_path / "figs"
    rc = ifd.main([
        str(log), "--out-dir", str(out_dir), "--fig-dir", str(fig_dir),
        "--model", str(ROOT / "simulation" / "results" / "range_results.json"),
    ])
    assert rc == 0
    chart = fig_dir / "field_vs_model_delivery.png"
    assert chart.is_file() and chart.stat().st_size > 5000
    assert chart.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    doc = json.loads((out_dir / "field_results.json").read_text(encoding="utf-8"))
    assert doc["chart"] == str(chart)
    out = capsys.readouterr().out
    assert "FIELD-MEASURED DATA" in out
    assert "field_results.csv" in out and "Wrote" in out
    # No field results leak into the repository results directory.
    assert not (ROOT / "simulation" / "results" / "field_results.json").exists()


def test_field_results_chart_handles_unmatched_environment(tmp_path):
    groups = [
        {"environment": "custom_terrain", "environment_label": "Custom terrain", "distance_m": 250.0,
         "trials": 5, "delivered": 4, "delivery_probability": 0.8, "ci95_low": 0.38, "ci95_high": 0.96},
        {"environment": "open_desert", "environment_label": "Open desert", "distance_m": 500.0,
         "trials": 3, "delivered": 3, "delivery_probability": 1.0, "ci95_low": 0.44, "ci95_high": 1.0},
    ]
    out = ifd.make_comparison_chart(groups, None, tmp_path / "chart.png")
    assert out.is_file() and out.stat().st_size > 5000
