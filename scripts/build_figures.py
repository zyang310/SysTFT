"""Build the writeup's SVG figures from the frozen results in docs/results.

Writes plain SVG with the standard library so the figures need no plotting
dependency and render the same on GitHub Pages and in the slides.

    python scripts/build_figures.py
"""

import json
from html import escape
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs" / "results"
ASSETS = ROOT / "docs" / "assets"

PLACEMENT_TARGET = 3.5
COST_TARGET = 0.40

LABELS = {
    "k-full": "Full version",
    "k-no-meta": "No team lists",
    "k-sim-only": "No live-game list",
    "k-no-primer": "No strategy advice",
    "k-min": "No advice or lists",
    "s2": "Scripted player (S2)",
}

# Light-mode roles. One hue for the model-driven arms, gray for the scripted
# benchmark, so the eye separates "agent" from "baseline" before reading labels.
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e4e4e4"
AGENT = "#257de0"
BASELINE = "#8a8a8a"
TARGET = "#f47230"
FONT = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"


def svg(width: int, height: int, title: str, body: list[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}" '
            f'font-family="{FONT}" font-size="13">',
            f"<title>{escape(title)}</title>",
            f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
            *body,
            "</svg>",
            "",
        ]
    )


def text(x, y, s, *, anchor="start", fill=TEXT, size=13, weight="normal") -> str:
    # The white halo keeps labels legible where they cross a gridline or target line.
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" fill="{fill}" '
        f'font-size="{size}" font-weight="{weight}" stroke="#ffffff" stroke-width="4" '
        f'stroke-linejoin="round" paint-order="stroke">{escape(s)}</text>'
    )


def placement_figure(arms: dict) -> str:
    """Mean held-out placement with 95% range per condition, target line at 3.5."""
    width, height = 720, 352
    left, right, top, row = 170, 30, 78, 36
    lo, hi = 1.0, 6.0

    def x(v: float) -> float:
        return left + (v - lo) / (hi - lo) * (width - left - right)

    order = list(LABELS)
    axis_y = top + row * len(order) + 6
    body = [
        text(
            16,
            24,
            "Average place on held-out games (lower is better)",
            size=15,
            weight="600",
        ),
        text(
            16,
            42,
            "25 seeds per version; lines show 95% ranges; n = finished games",
            fill=TEXT_2,
            size=12,
        ),
    ]
    for tick in range(1, 7):
        body.append(
            f'<line x1="{x(tick):.1f}" y1="{top - 8}" x2="{x(tick):.1f}" y2="{axis_y}" stroke="{GRID}"/>'
        )
        body.append(
            text(x(tick), axis_y + 18, f"{tick}", anchor="middle", fill=TEXT_2, size=12)
        )
    body.append(
        text(
            x(3.5),
            axis_y + 36,
            "average final place (1st–8th)",
            anchor="middle",
            fill=TEXT_2,
            size=12,
        )
    )
    tx = x(PLACEMENT_TARGET)
    body.append(
        f'<line x1="{tx:.1f}" y1="{top - 12}" x2="{tx:.1f}" y2="{axis_y}" '
        f'stroke="{TARGET}" stroke-width="2" stroke-dasharray="5 4"/>'
    )
    body.append(text(tx + 6, top - 14, "target ≤ 3.5", fill=TEXT, size=12))

    for i, key in enumerate(order):
        arm = arms[key]
        cy = top + row * i + row / 2
        color = BASELINE if key == "s2" else AGENT
        m = arm["mean_placement"]
        c_lo, c_hi = arm["placement_ci95"]
        weight = "600" if key == "k-full" else "normal"
        body.append(text(left - 12, cy + 4, LABELS[key], anchor="end", weight=weight))
        tip = f"{LABELS[key]}: mean {m:.2f}, 95% range [{c_lo:.2f}, {c_hi:.2f}], n = {arm['games']}"
        body.append(f"<g><title>{escape(tip)}</title>")
        body.append(
            f'<line x1="{x(c_lo):.1f}" y1="{cy:.1f}" x2="{x(c_hi):.1f}" y2="{cy:.1f}" '
            f'stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
        )
        body.append(
            f'<circle cx="{x(m):.1f}" cy="{cy:.1f}" r="5.5" fill="{color}" stroke="#ffffff" stroke-width="2"/>'
        )
        body.append("</g>")
        body.append(
            text(
                x(c_hi) + 10,
                cy + 4,
                f"{m:.2f}  (n={arm['games']})",
                fill=TEXT_2,
                size=12,
            )
        )
    return svg(width, height, "Average place on held-out games", body)


def cost_figure(arms: dict) -> str:
    """Cost per game against mean placement, with both targets marked."""
    width, height = 720, 400
    left, right, top, bottom = 70, 150, 56, 56
    x_lo, x_hi = 0.0, 0.45
    y_lo, y_hi = 1.0, 4.5  # better placement plotted higher

    def x(v: float) -> float:
        return left + (v - x_lo) / (x_hi - x_lo) * (width - left - right)

    def y(v: float) -> float:
        return top + (v - y_lo) / (y_hi - y_lo) * (height - top - bottom)

    body = [
        text(
            16,
            24,
            "Cost per game against average place (held-out)",
            size=15,
            weight="600",
        ),
        text(
            16,
            42,
            "Shaded region meets both targets: place ≤ 3.5 and ≤ $0.40 per game",
            fill=TEXT_2,
            size=12,
        ),
        f'<rect x="{x(0):.1f}" y="{y(y_lo):.1f}" width="{x(COST_TARGET) - x(0):.1f}" '
        f'height="{y(PLACEMENT_TARGET) - y(y_lo):.1f}" fill="{TARGET}" fill-opacity="0.07"/>',
    ]
    for tick in (0.0, 0.1, 0.2, 0.3, 0.4):
        body.append(
            f'<line x1="{x(tick):.1f}" y1="{top}" x2="{x(tick):.1f}" y2="{height - bottom}" stroke="{GRID}"/>'
        )
        body.append(
            text(
                x(tick),
                height - bottom + 18,
                f"${tick:.2f}",
                anchor="middle",
                fill=TEXT_2,
                size=12,
            )
        )
    for tick in (1, 2, 3, 4):
        body.append(
            f'<line x1="{left}" y1="{y(tick):.1f}" x2="{width - right}" y2="{y(tick):.1f}" stroke="{GRID}"/>'
        )
        body.append(
            text(left - 10, y(tick) + 4, f"{tick}", anchor="end", fill=TEXT_2, size=12)
        )
    body.append(
        text(
            (left + width - right) / 2,
            height - 14,
            "average model cost per game (USD)",
            anchor="middle",
            fill=TEXT_2,
            size=12,
        )
    )
    body.append(
        f'<text transform="translate(20 {(top + height - bottom) / 2:.1f}) rotate(-90)" '
        f'text-anchor="middle" fill="{TEXT_2}" font-size="12">average place (higher on the chart is better)</text>'
    )
    dash = f'stroke="{TARGET}" stroke-width="2" stroke-dasharray="5 4"'
    body.append(
        f'<line x1="{x(COST_TARGET):.1f}" y1="{top}" x2="{x(COST_TARGET):.1f}" y2="{height - bottom}" {dash}/>'
    )
    body.append(
        f'<line x1="{left}" y1="{y(PLACEMENT_TARGET):.1f}" x2="{width - right}" y2="{y(PLACEMENT_TARGET):.1f}" {dash}/>'
    )
    body.append(
        text(
            width - right + 6,
            y(PLACEMENT_TARGET) + 4,
            "place target",
            fill=TEXT,
            size=12,
        )
    )
    body.append(text(x(COST_TARGET) + 4, top - 4, "cost target", fill=TEXT, size=12))

    # Model arms sit within ~$0.03 and ~1 place of each other, so labels are
    # offset by hand to avoid collisions rather than placed by a fixed rule.
    nudge = {
        "k-full": (10, -8, "start"),
        "k-sim-only": (-10, 14, "end"),
        "k-no-meta": (10, 14, "start"),
        "k-min": (-10, 4, "end"),
        "k-no-primer": (-10, 4, "end"),
        "s2": (10, 4, "start"),
    }
    for key, arm in arms.items():
        cost = arm.get("mean_total_cost_usd") or 0.0
        m = arm["mean_placement"]
        color = BASELINE if key == "s2" else AGENT
        tip = f"{LABELS[key]}: ${cost:.3f} per game, average place {m:.2f}"
        body.append(
            f'<g><title>{escape(tip)}</title><circle cx="{x(cost):.1f}" cy="{y(m):.1f}" r="5.5" '
            f'fill="{color}" stroke="#ffffff" stroke-width="2"/></g>'
        )
        dx, dy, anchor = nudge[key]
        weight = "600" if key == "k-full" else "normal"
        body.append(
            text(
                x(cost) + dx,
                y(m) + dy,
                LABELS[key],
                anchor=anchor,
                size=12,
                weight=weight,
            )
        )
    return svg(width, height, "Cost per game against average place", body)


def lobby_differences(lobbies: list[dict]) -> list[tuple[int, float]]:
    rows = []
    for lobby in lobbies:
        if lobby["status"] != "ok":
            continue
        by_arm: dict[str, list[int]] = {}
        for seat in lobby["seats"]:
            by_arm.setdefault(seat["arm"], []).append(seat["placement"])
        (control,) = [arm for arm in by_arm if arm != "k-full"]
        rows.append((lobby["seed"], mean(by_arm["k-full"]) - mean(by_arm[control])))
    return rows


def lobby_figure(lobby: dict) -> str:
    """Per-lobby K-full minus no-checkpoint difference, with the bootstrap CI."""
    rows = lobby_differences(lobby["lobbies"])
    summary = lobby["placement"]
    assert len(rows) == summary["n"], (len(rows), summary["n"])
    assert abs(mean(d for _, d in rows) - summary["mean_difference"]) < 1e-9

    width, height = 720, 250
    left, right, top = 40, 40, 80
    lo, hi = -3.5, 3.5

    def x(v: float) -> float:
        return left + (v - lo) / (hi - lo) * (width - left - right)

    strip_y, ci_y = top + 40, top + 100
    body = [
        text(
            16,
            24,
            "Eight-seat lobbies: full version minus no-checkpoint version",
            size=15,
            weight="600",
        ),
        text(
            16,
            42,
            "Each dot is one lobby (4 seats per version). Left of zero favors the checkpoint.",
            fill=TEXT_2,
            size=12,
        ),
    ]
    for tick in range(-3, 4):
        body.append(
            f'<line x1="{x(tick):.1f}" y1="{top}" x2="{x(tick):.1f}" y2="{ci_y + 16}" '
            f'stroke="{TEXT_2 if tick == 0 else GRID}"/>'
        )
        body.append(
            text(
                x(tick),
                ci_y + 34,
                f"{tick:+d}" if tick else "0",
                anchor="middle",
                fill=TEXT_2,
                size=12,
            )
        )
    body.append(
        text(
            width / 2,
            ci_y + 54,
            "difference in average place",
            anchor="middle",
            fill=TEXT_2,
            size=12,
        )
    )
    body.append(text(x(lo) + 2, top - 8, "← checkpoint better", fill=TEXT_2, size=12))
    body.append(
        text(
            x(hi) - 2, top - 8, "checkpoint worse →", anchor="end", fill=TEXT_2, size=12
        )
    )

    seen: dict[float, int] = {}
    for seed, diff in sorted(rows, key=lambda r: r[1]):
        stack = seen.get(diff, 0)
        seen[diff] = stack + 1
        cy = strip_y - stack * 14
        body.append(
            f'<g><title>Lobby {seed}: {diff:+.2f}</title><circle cx="{x(diff):.1f}" cy="{cy:.1f}" '
            f'r="5.5" fill="{AGENT}" stroke="#ffffff" stroke-width="2"/></g>'
        )
    c_lo, c_hi = summary["ci95"]
    m = summary["mean_difference"]
    tip = f"Mean {m:+.2f}, 95% range [{c_lo:+.2f}, {c_hi:+.2f}], {summary['n']} lobbies"
    body.append(f"<g><title>{escape(tip)}</title>")
    body.append(
        f'<line x1="{x(c_lo):.1f}" y1="{ci_y}" x2="{x(c_hi):.1f}" y2="{ci_y}" stroke="{TEXT}" '
        f'stroke-width="2" stroke-linecap="round"/>'
    )
    body.append(
        f'<rect x="{x(m) - 5:.1f}" y="{ci_y - 5}" width="10" height="10" fill="{TEXT}"/>'
    )
    body.append("</g>")
    body.append(
        text(
            x(c_hi) + 10,
            ci_y + 4,
            f"average {m:+.2f} [{c_lo:+.2f}, {c_hi:+.2f}]",
            fill=TEXT,
            size=12,
        )
    )
    return svg(width, height, "Eight-seat lobby checkpoint differences", body)


def main() -> None:
    heldout = json.loads((RESULTS / "knowledge-heldout.json").read_text())
    lobby = json.loads((RESULTS / "lobby-checkpoint.json").read_text())
    ASSETS.mkdir(parents=True, exist_ok=True)
    figures = {
        "heldout-placement.svg": placement_figure(heldout["arms"]),
        "heldout-cost.svg": cost_figure(heldout["arms"]),
        "lobby-checkpoint.svg": lobby_figure(lobby),
    }
    for name, content in figures.items():
        (ASSETS / name).write_text(content)
        print(f"wrote docs/assets/{name}")


if __name__ == "__main__":
    main()
