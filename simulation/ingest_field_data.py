#!/usr/bin/env python3
"""Import REAL field range-test measurements for LIGHTINGALE.

The simulator in ``link_model.py`` never invents field data. When a real range
test is run using ``docs/field-test-protocol.md``, record one row per SOS press
in a CSV shaped like ``simulation/field_data_template.csv`` and import it:

    python simulation/ingest_field_data.py path/to/field_log.csv

Outputs (kept strictly separate from simulator output):
    simulation/results/field_results.csv     aggregated, ``data_kind=field-measured``
    simulation/results/field_results.json    metadata + groups + model comparison
    docs/figures/field_vs_model_delivery.png measured points vs simulated model

The template itself has no data rows and is rejected — fill it from a real
test log first. Validation errors exit with code 2 and list every bad row.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_COLUMNS: tuple[str, ...] = ("environment", "distance_m", "delivered")
KNOWN_COLUMNS: tuple[str, ...] = (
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
)

TRUE_VALUES = {"1", "true", "yes", "y", "delivered", "ok", "pass"}
FALSE_VALUES = {"0", "false", "no", "n", "failed", "fail", "no-ack", "no_ack", ""}

CSV_FIELDS: list[str] = [
    "data_kind",
    "environment",
    "distance_m",
    "trials",
    "delivered",
    "delivery_probability",
    "ci95_low",
    "ci95_high",
    "rssi_samples",
    "mean_rssi_dbm",
    "snr_samples",
    "mean_snr_db",
    "mean_attempts",
    "time_samples",
    "delivery_time_mean_s",
    "delivery_time_median_s",
    "delivery_time_p95_s",
    "sites",
]

FIELD_NOTICE = (
    "FIELD-MEASURED DATA imported from a range-test log. Distinct from and never "
    "mixed into simulated-model files (range_results.*, mesh_results.*)."
)


class FieldDataError(ValueError):
    """Raised when a field log cannot be imported (with all row errors)."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #


def _slug_env(raw: str) -> str:
    """Normalise an environment name into a lookup key (``Open desert`` -> ``open_desert``)."""
    out = []
    for ch in raw.strip().lower():
        if ch.isalnum() or ch == "_":
            out.append(ch)
        elif ch in " -/":
            out.append("_")
    return "_".join(part for part in "".join(out).split("_") if part)


def _parse_delivered(raw: str) -> bool:
    val = raw.strip().lower()
    if val in TRUE_VALUES:
        return True
    if val in FALSE_VALUES:
        return False
    raise ValueError(f"delivered must be 1/0 (or yes/no), got {raw!r}")


def _opt_float(raw: str) -> float | None:
    val = raw.strip()
    if val == "":
        return None
    return float(val)


def _percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    idx = min(len(sorted_values) - 1, max(0, math.ceil(q * len(sorted_values)) - 1))
    return float(sorted_values[idx])


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> tuple[float | None, float | None]:
    """95% Wilson score interval for a binomial proportion."""

    if trials <= 0:
        return None, None
    if not 0 <= successes <= trials:
        raise ValueError("successes must be within 0..trials")
    p = successes / trials
    denom = 1.0 + z * z / trials
    centre = (p + z * z / (2.0 * trials)) / denom
    half = z * math.sqrt(p * (1.0 - p) / trials + z * z / (4.0 * trials * trials)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def read_field_rows(csv_path: Path) -> tuple[list[dict[str, Any]], int, str]:
    """Parse and validate a field log.

    Returns ``(rows, non_empty_data_rows, sha256)``. Raises :class:`FieldDataError`
    with every detected problem rather than importing partial data.
    """

    path = Path(csv_path)
    if not path.is_file():
        raise FieldDataError(f"field log not found: {path}")
    raw_bytes = path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FieldDataError(f"{path} is not valid UTF-8: {exc}") from exc

    # Drop blank lines and "#" comments (the template uses them for instructions).
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise FieldDataError(f"{path} has no CSV header / data rows")

    reader = csv.DictReader(lines)
    if reader.fieldnames is None:
        raise FieldDataError(f"{path} has no CSV header")
    header = [(name or "").strip() for name in reader.fieldnames]
    reader.fieldnames = header
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise FieldDataError(f"{path} is missing required column(s): {', '.join(missing)}")
    unknown = [c for c in header if c and c not in KNOWN_COLUMNS]
    if unknown:
        raise FieldDataError(f"{path} has unknown column(s): {', '.join(unknown)} (expected {', '.join(KNOWN_COLUMNS)})")

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    total_rows = 0

    for line_no, raw in enumerate(reader, start=2):
        if not any((v or "").strip() for v in raw.values()):
            continue
        total_rows += 1
        label = f"row {line_no}"
        try:
            env_raw = (raw.get("environment") or "").strip()
            if not env_raw:
                raise ValueError("environment is empty")
            env_key = _slug_env(env_raw)
            if not env_key:
                raise ValueError("environment must contain letters or digits")

            dist = float((raw.get("distance_m") or "").strip())
            if not math.isfinite(dist) or dist <= 0:
                raise ValueError("distance_m must be a finite number > 0")

            delivered = _parse_delivered(raw.get("delivered") or "")

            attempts = _opt_float(raw.get("attempts") or "")
            if attempts is not None:
                if attempts != int(attempts) or not 1 <= int(attempts) <= 10:
                    raise ValueError("attempts must be a whole number 1..10")
                attempts = int(attempts)
                if not delivered:
                    attempts = None

            rssi = _opt_float(raw.get("rssi_dbm") or "")
            if rssi is not None and not (-160.0 <= rssi <= 10.0):
                raise ValueError("rssi_dbm outside plausible range -160..10")
            snr = _opt_float(raw.get("snr_db") or "")
            if snr is not None and not (-40.0 <= snr <= 40.0):
                raise ValueError("snr_db outside plausible range -40..40")

            delivery_s = _opt_float(raw.get("delivery_time_s") or "")
            if delivery_s is not None:
                if delivery_s < 0 or not math.isfinite(delivery_s):
                    raise ValueError("delivery_time_s must be >= 0")
                if not delivered:
                    delivery_s = None
        except ValueError as exc:
            errors.append(f"{label}: {exc}")
            continue

        rows.append(
            {
                "timestamp": (raw.get("timestamp") or "").strip(),
                "site": (raw.get("site") or "").strip(),
                "environment": env_key,
                "environment_label": env_raw,
                "distance_m": dist,
                "test_id": (raw.get("test_id") or "").strip(),
                "delivered": delivered,
                "attempts": attempts,
                "rssi_dbm": rssi,
                "snr_db": snr,
                "delivery_time_s": delivery_s,
                "operator": (raw.get("operator") or "").strip(),
                "notes": (raw.get("notes") or "").strip(),
            }
        )

    if errors:
        raise FieldDataError(f"{path}: {len(errors)} invalid row(s)", errors)
    if not rows:
        raise FieldDataError(
            f"{path}: no data rows found (the template is header-only; fill it from a real field test)"
        )
    return rows, total_rows, digest


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #


def aggregate_field_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate per-press rows into one row per (environment, distance)."""

    groups: dict[tuple[str, float], list[dict[str, Any]]] = {}
    labels: dict[str, str] = {}
    for row in rows:
        key = (row["environment"], float(row["distance_m"]))
        groups.setdefault(key, []).append(row)
        labels.setdefault(row["environment"], row.get("environment_label") or row["environment"])

    out: list[dict[str, Any]] = []
    for (env, dist) in sorted(groups, key=lambda k: (k[0], k[1])):
        items = groups[(env, dist)]
        trials = len(items)
        delivered_items = [r for r in items if r["delivered"]]
        delivered = len(delivered_items)
        lo, hi = wilson_interval(delivered, trials)
        rssi_vals = [float(r["rssi_dbm"]) for r in items if r["rssi_dbm"] is not None]
        snr_vals = [float(r["snr_db"]) for r in items if r["snr_db"] is not None]
        time_vals = sorted(
            float(r["delivery_time_s"]) for r in items if r["delivered"] and r["delivery_time_s"] is not None
        )
        attempt_vals = [int(r["attempts"]) for r in delivered_items if r["attempts"] is not None]
        sites = sorted({r["site"] for r in items if r["site"]})
        out.append(
            {
                "data_kind": "field-measured",
                "environment": env,
                "environment_label": labels.get(env, env),
                "distance_m": dist,
                "trials": trials,
                "delivered": delivered,
                "delivery_probability": delivered / trials,
                "ci95_low": lo,
                "ci95_high": hi,
                "rssi_samples": len(rssi_vals),
                "mean_rssi_dbm": (sum(rssi_vals) / len(rssi_vals)) if rssi_vals else None,
                "snr_samples": len(snr_vals),
                "mean_snr_db": (sum(snr_vals) / len(snr_vals)) if snr_vals else None,
                "mean_attempts": (sum(attempt_vals) / len(attempt_vals)) if attempt_vals else None,
                "time_samples": len(time_vals),
                "delivery_time_mean_s": (sum(time_vals) / len(time_vals)) if time_vals else None,
                "delivery_time_median_s": _percentile(time_vals, 0.50),
                "delivery_time_p95_s": _percentile(time_vals, 0.95),
                "sites": "; ".join(sites),
            }
        )
    return out


def _write_field_csv(path: Path, groups: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for g in groups:
            out: dict[str, Any] = {}
            for key in CSV_FIELDS:
                val = g.get(key)
                if val is None:
                    out[key] = ""
                elif key == "distance_m":
                    out[key] = f"{float(val):.1f}"
                elif key in ("trials", "delivered", "rssi_samples", "snr_samples", "time_samples"):
                    out[key] = int(val)
                elif isinstance(val, float):
                    out[key] = f"{val:.6f}"
                else:
                    out[key] = val
            writer.writerow(out)


def compare_with_model(
    groups: list[dict[str, Any]], model_doc: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Pair field groups with same (environment, distance) rows from the simulator."""

    if not model_doc:
        return []
    model_rows = model_doc.get("results") or []
    lookup: dict[tuple[str, float], dict[str, Any]] = {}
    for r in model_rows:
        try:
            lookup[(str(r["environment"]), round(float(r["distance_m"]), 3))] = r
        except (KeyError, TypeError, ValueError):
            continue

    comparisons: list[dict[str, Any]] = []
    for g in groups:
        m = lookup.get((g["environment"], round(g["distance_m"], 3)))
        if m is None:
            continue
        comparisons.append(
            {
                "environment": g["environment"],
                "distance_m": g["distance_m"],
                "field_trials": g["trials"],
                "field_delivery_probability": g["delivery_probability"],
                "model_delivery_probability": m.get("delivery_probability"),
                "delivery_probability_delta_field_minus_model": (
                    g["delivery_probability"] - float(m["delivery_probability"])
                    if m.get("delivery_probability") is not None
                    else None
                ),
                "field_median_delivery_time_s": g["delivery_time_median_s"],
                "model_median_delivery_time_s": m.get("delivery_time_median_s"),
                "model_data_kind": m.get("data_kind", model_doc.get("data_kind")),
            }
        )
    return comparisons


# --------------------------------------------------------------------------- #
# Chart
# --------------------------------------------------------------------------- #


def make_comparison_chart(
    groups: list[dict[str, Any]],
    model_doc: dict[str, Any] | None,
    out_path: Path,
) -> Path:
    from simulation.charts import (
        ENV_COLORS,
        ENV_MARKERS,
        PALETTE,
        add_footer,
        get_pyplot,
        save_figure,
        style_axes,
    )

    plt = get_pyplot()
    fig, ax = plt.subplots(figsize=(9.4, 4.4))
    style_axes(ax)

    model_rows = (model_doc or {}).get("results") or []
    model_envs: list[str] = []
    for r in model_rows:
        env = str(r.get("environment"))
        if env not in model_envs:
            model_envs.append(env)
    field_envs: list[str] = []
    for g in groups:
        if g["environment"] not in field_envs:
            field_envs.append(g["environment"])
    all_dists = sorted({float(r["distance_m"]) for r in model_rows if r.get("distance_m")} | {g["distance_m"] for g in groups})

    fallback_colors = [PALETTE["blue"], PALETTE["petrol_light"], PALETTE["vermilion"], PALETTE["amber"]]
    fallback_markers = ["o", "s", "^", "D"]

    # Simulated model curves (dashed, lighter) — clearly distinguishable from measured points.
    for env in model_envs:
        env_rows = sorted(
            (r for r in model_rows if str(r.get("environment")) == env and r.get("distance_m")),
            key=lambda r: float(r["distance_m"]),
        )
        if not env_rows:
            continue
        color = ENV_COLORS.get(env, PALETTE["muted"])
        ax.plot(
            [float(r["distance_m"]) for r in env_rows],
            [100.0 * float(r["delivery_probability"]) for r in env_rows],
            color=color, linestyle="--", linewidth=1.4, alpha=0.65,
            label=f"model (simulated): {env.replace('_', ' ')}",
        )

    # Field measurements: solid error bars + filled markers, labelled with n.
    for i, env in enumerate(field_envs):
        env_groups = sorted((g for g in groups if g["environment"] == env), key=lambda g: g["distance_m"])
        color = ENV_COLORS.get(env, fallback_colors[i % len(fallback_colors)])
        marker = ENV_MARKERS.get(env, fallback_markers[i % len(fallback_markers)])
        xs = [g["distance_m"] for g in env_groups]
        ys = [100.0 * g["delivery_probability"] for g in env_groups]
        yerr_lo = [100.0 * (g["delivery_probability"] - (g["ci95_low"] or g["delivery_probability"])) for g in env_groups]
        yerr_hi = [100.0 * ((g["ci95_high"] or g["delivery_probability"]) - g["delivery_probability"]) for g in env_groups]
        ax.errorbar(
            xs, ys, yerr=[yerr_lo, yerr_hi], color=color, marker=marker, markersize=8,
            linewidth=2.0, capsize=4, elinewidth=1.3, zorder=5,
            label=f"measured (field): {env.replace('_', ' ')}",
        )
        for g, x, y in zip(env_groups, xs, ys):
            ax.annotate(
                f"n={g['trials']}", (x, y), textcoords="offset points", xytext=(7, 7),
                fontsize=7.5, color=PALETTE["ink"],
            )

    ax.set_xscale("log")
    if all_dists:
        ax.set_xticks(all_dists)
        ax.set_xticklabels([f"{d:g} m" for d in all_dists], fontsize=8.5)
        ax.xaxis.set_minor_locator(plt.NullLocator())
        ax.set_xlim(all_dists[0] * 0.8, all_dists[-1] * 1.25)
    ax.set_ylim(-5, 108)
    ax.set_xlabel("Distance (log scale)")
    ax.set_ylabel("SOS delivery probability (%)")
    ax.set_title(
        "Field measurements vs simulated model: SOS delivery probability",
        fontsize=11, fontweight="bold",
    )
    ax.legend(fontsize=7.2, loc="center left", bbox_to_anchor=(1.01, 0.5), framealpha=0.95)
    add_footer(
        fig,
        "Points: FIELD-MEASURED (95% Wilson CI, n = trials).  Dashed lines: simulated model — not field data.",
        y=-0.03,
    )
    save_figure(fig, out_path)
    return out_path


# --------------------------------------------------------------------------- #
# Import pipeline
# --------------------------------------------------------------------------- #


def import_field_log(
    csv_path: Path,
    *,
    out_dir: Path,
    model_path: Path | None = None,
    charts: bool = True,
    fig_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate, aggregate and write field results. Returns the JSON document."""

    rows, total_rows, digest = read_field_rows(Path(csv_path))
    groups = aggregate_field_rows(rows)

    model_doc: dict[str, Any] | None = None
    if model_path is not None and Path(model_path).is_file():
        try:
            model_doc = json.loads(Path(model_path).read_text(encoding="utf-8"))
            if model_doc.get("data_kind") != "simulated-model":
                model_doc = None
        except (ValueError, OSError):
            model_doc = None
    comparisons = compare_with_model(groups, model_doc)

    # Warnings are regenerated cheaply from rows that lack latency (kept in doc for transparency).
    warnings: list[str] = []
    for g in groups:
        if g["time_samples"] < g["delivered"]:
            warnings.append(
                f"{g['environment']} @ {g['distance_m']:g} m: {g['delivered'] - g['time_samples']} delivered "
                f"press(es) missing delivery_time_s"
            )

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_field_csv(out_dir / "field_results.csv", groups)

    chart_path: Path | None = None
    if charts:
        chart_path = make_comparison_chart(groups, model_doc, (Path(fig_dir) if fig_dir else ROOT / "docs" / "figures") / "field_vs_model_delivery.png")

    doc: dict[str, Any] = {
        "data_kind": "field-measured",
        "notice": FIELD_NOTICE,
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_file": str(csv_path),
        "source_sha256": digest,
        "rows_imported": len(rows),
        "non_empty_rows": total_rows,
        "warnings": warnings,
        "groups": groups,
        "comparison_with_model": comparisons,
        "model_compared": {
            "source": str(model_path) if model_doc is not None else None,
            "data_kind": model_doc.get("data_kind") if model_doc is not None else None,
        },
        "chart": str(chart_path) if chart_path is not None else None,
    }
    (out_dir / "field_results.json").write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return doc


def print_summary(doc: dict[str, Any], out_dir: Path) -> None:
    print("LIGHTINGALE field data import — FIELD-MEASURED DATA (not simulated)")
    print(f"source: {doc['source_file']}  sha256={doc['source_sha256'][:16]}…  rows={doc['rows_imported']}")
    print("\n| Environment | Distance | Trials | Delivered | Delivery (95% CI) | Mean RSSI | Mean SNR | Median ACK time |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for g in doc["groups"]:
        def fmt(v: float | None, spec: str, unit: str = "") -> str:
            return "—" if v is None else f"{v:{spec}}{unit}"
        rssi = fmt(g["mean_rssi_dbm"], ".1f", " dBm")
        snr = fmt(g["mean_snr_db"], ".1f", " dB")
        med = fmt(g["delivery_time_median_s"], ".2f", " s")
        print(
            f"| {g['environment_label']} | {g['distance_m']:.0f} m | {g['trials']} | {g['delivered']} | "
            f"{100 * g['delivery_probability']:.1f}% ({fmt(None if g['ci95_low'] is None else 100 * g['ci95_low'], '.0f')}–"
            f"{fmt(None if g['ci95_high'] is None else 100 * g['ci95_high'], '.0f')}%) | {rssi} | {snr} | {med} |"
        )
    if doc["warnings"]:
        print("\nWarnings:")
        for w in doc["warnings"]:
            print(f"  - {w}")
    if doc["comparison_with_model"]:
        print("\nField vs simulated model (same environment + distance):")
        for c in doc["comparison_with_model"]:
            if c["model_delivery_probability"] is None:
                continue
            print(
                f"  {c['environment']} @ {c['distance_m']:g} m: field {100 * c['field_delivery_probability']:.1f}% "
                f"vs model {100 * float(c['model_delivery_probability']):.1f}% "
                f"(delta {100 * c['delivery_probability_delta_field_minus_model']:+.1f} pp)"
            )
    print(f"\nWrote {out_dir / 'field_results.csv'} (data_kind=field-measured)")
    print(f"Wrote {out_dir / 'field_results.json'}")
    if doc.get("chart"):
        print(f"Wrote {doc['chart']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import LIGHTINGALE field range-test measurements (CSV)")
    parser.add_argument("csv_path", nargs="?", default=str(ROOT / "simulation" / "field_data_template.csv"),
                        help="field log CSV (see simulation/field_data_template.csv)")
    parser.add_argument("--out-dir", default=str(ROOT / "simulation" / "results"))
    parser.add_argument("--model", default=str(ROOT / "simulation" / "results" / "range_results.json"),
                        help="simulated-model JSON to compare against (optional)")
    parser.add_argument("--fig-dir", default=str(ROOT / "docs" / "figures"))
    parser.add_argument("--no-charts", action="store_true")
    args = parser.parse_args(argv)

    try:
        doc = import_field_log(
            Path(args.csv_path),
            out_dir=Path(args.out_dir),
            model_path=Path(args.model) if args.model else None,
            charts=not args.no_charts,
            fig_dir=Path(args.fig_dir),
        )
    except FieldDataError as exc:
        print(f"error: {exc}", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    print_summary(doc, Path(args.out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
