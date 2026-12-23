"""Shared matplotlib setup and palette for LIGHTINGALE simulation charts."""

from __future__ import annotations

from typing import Any

# Palette echoes the dashboard's desert-dusk console but optimised for print.
PALETTE: dict[str, str] = {
    "petrol": "#0B2B33",
    "petrol_light": "#14505C",
    "sand": "#F2D8A7",
    "paper": "#FBF7EE",
    "amber": "#D98B1C",
    "vermilion": "#D2502F",
    "green": "#2F9E77",
    "blue": "#2B7FA8",
    "ink": "#102A31",
    "muted": "#5B6B6E",
    "grid": "#D9D2C2",
}

ENV_COLORS: dict[str, str] = {
    "open_desert": PALETTE["green"],
    "scrub_dunes": PALETTE["amber"],
    "village_walls": PALETTE["vermilion"],
}

ENV_MARKERS: dict[str, str] = {
    "open_desert": "o",
    "scrub_dunes": "s",
    "village_walls": "^",
}

SIM_NOTICE = (
    "SIMULATED MODEL output - not field data. Replace with measured results via "
    "simulation/ingest_field_data.py."
)


def get_pyplot():
    """Import matplotlib with a non-interactive backend."""

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def style_axes(ax: Any, *, grid_axis: str = "y") -> None:
    """Apply the shared clean look to an axes object."""

    ax.set_facecolor("white")
    ax.grid(True, axis=grid_axis, color=PALETTE["grid"], linewidth=0.8, alpha=0.9)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(PALETTE["muted"])
    ax.tick_params(colors=PALETTE["ink"], labelsize=9)
    ax.xaxis.label.set_color(PALETTE["ink"])
    ax.yaxis.label.set_color(PALETTE["ink"])
    ax.title.set_color(PALETTE["ink"])


def add_footer(fig: Any, text: str, *, y: float = 0.01) -> None:
    """Add a small footer note to a figure."""

    fig.text(0.5, y, text, ha="center", va="bottom", fontsize=8, color=PALETTE["muted"])


def save_figure(fig: Any, path: Any, *, dpi: int = 150) -> None:
    """Save and close a figure, creating parent directories."""

    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(p, dpi=dpi, bbox_inches="tight", facecolor="white")
    import matplotlib.pyplot as plt

    plt.close(fig)
