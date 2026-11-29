"""A browser replay of one game (D-53): board, bench, shop and HP per round.

    python scripts/view_game.py runs/play/a/arm_a/149905
    python scripts/view_game.py runs/play/a/arm_a/149905 --open

Reads the folder's trace.jsonl and result.json and writes view.html next to
them: one self-contained page (no network) with a round slider. Board units
are drawn on their hexes in games run after D-53, and listed in older ones.
Games without board snapshots (arm S, games before D-52) can't be drawn.
"""

import argparse
import json
import sys
import webbrowser
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHAMPIONS = REPO_ROOT / "data" / "champions.json"


def costs() -> dict[str, int]:
    """Champion display name -> shop cost, for colouring units."""
    return {c["display_name"]: c["cost"] for c in json.loads(CHAMPIONS.read_text())}


def rounds_from(events: list[dict]) -> list[dict]:
    """One entry per round, in trace order, holding what the page draws.

    A plan is listed under the round it reached the ledger (recorded_round),
    not the round Sol was asked in, so the page shows when Jev had it.
    """
    order, by_round = [], defaultdict(list)
    for e in events:
        key = e["round"]
        if e["kind"] == "plan":
            key = e["payload"].get("recorded_round") or key
        if key not in by_round:
            order.append(key)
        by_round[key].append(e)
    out = []
    for round_id in order:
        entry = {"round": round_id, "start": None, "end": None, "log": []}
        for e in by_round[round_id]:
            p = e["payload"]
            if e["kind"] == "board":
                entry["start" if p["phase"] == "start" else "end"] = p
            elif e["kind"] == "decision":
                entry["log"].append(
                    {
                        "who": "jev",
                        "text": p.get("label") or f"action {p['action']}",
                        # Arm S decisions carry no confidence.
                        "note": ""
                        if p.get("confidence") is None
                        else f"{p['confidence']:.2f}",
                    }
                )
            elif e["kind"] == "plan" and p.get("status") == "written":
                plan = p["plan"]
                entry["log"].append(
                    {
                        "who": "sol",
                        "text": f"plan v{p['version']}: carry {plan.get('carry')}; "
                        f"targets {', '.join(plan.get('target_units') or [])}",
                        "note": f"asked {p['based_on_round']}"
                        + (" (late)" if p.get("late") else ""),
                        "detail": p.get("reason"),
                    }
                )
            elif e["kind"] == "pick":
                entry["log"].append(
                    {
                        "who": "sol",
                        "text": f"{p.get('kind')} pick"
                        + (
                            " (defaulted to the first option)"
                            if p.get("defaulted")
                            else ""
                        ),
                        "note": "",
                    }
                )
            elif e["kind"] == "trigger" and p.get("skipped"):
                entry["log"].append(
                    {
                        "who": "sol",
                        "text": f"skipped ({p.get('reason') or p.get('reasons')})",
                        "note": "",
                    }
                )
        if entry["start"] or entry["end"]:
            out.append(entry)
    return out


def render(folder: Path) -> Path:
    """Write folder/view.html and return its path."""
    events = [json.loads(line) for line in (folder / "trace.jsonl").open()]
    result_file = folder / "result.json"
    result = json.loads(result_file.read_text()) if result_file.is_file() else {}
    rounds = rounds_from(events)
    if not rounds:
        raise SystemExit(
            f"{folder}: no board snapshots in this game, so there is nothing to draw "
            "(arm S seats and games before D-52 don't record them)"
        )
    data = {
        "title": str(result.get("game_id") or folder.name),
        "result": {
            k: result.get(k)
            for k in (
                "arm",
                "seed",
                "status",
                "placement",
                "rounds_played",
                "planner_model",
                "executor_model",
            )
        },
        "costs": costs(),
        "rounds": rounds,
    }
    # "</" inside the JSON would end the <script> block early.
    blob = json.dumps(data).replace("</", "<\\/")
    page = PAGE.replace("__TITLE__", data["title"]).replace("__DATA__", blob)
    out = folder / "view.html"
    out.write_text(page, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--open", action="store_true", help="open it in a browser")
    args = parser.parse_args(argv)
    out = render(args.folder)
    print(f"wrote {out}")
    if args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ replay</title>
<style>
:root {
  --bg: #f6f5f2; --panel: #ffffff; --ink: #1d1d1f; --muted: #6b6b70;
  --line: #dcdad4; --hex: #ebe9e3; --accent: #2f6fd6; --hp: #3a9d5d; --low: #d0533a;
  --c1: #8a8f98; --c2: #2f9e5a; --c3: #2f6fd6; --c4: #9b4fd1; --c5: #d49b1a;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #16171a; --panel: #1f2125; --ink: #ececee; --muted: #9a9ba1;
    --line: #34363c; --hex: #2a2c31; --accent: #6ea0ff; --hp: #52c27a; --low: #ef6f55; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
  font: 14px/1.4 -apple-system, system-ui, "Segoe UI", sans-serif; }
main { max-width: 1100px; margin: 0 auto; padding: 16px; }
h1 { font-size: 18px; margin: 0 0 4px; }
.sub { color: var(--muted); margin-bottom: 12px; }
.controls { display: flex; gap: 12px; align-items: center; flex-wrap: wrap;
  background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
  padding: 10px 12px; margin-bottom: 12px; }
.controls input[type=range] { flex: 1; min-width: 160px; }
.round { font-weight: 600; font-size: 16px; min-width: 48px; }
button { font: inherit; color: var(--ink); background: var(--hex);
  border: 1px solid var(--line); border-radius: 6px; padding: 4px 10px; cursor: pointer; }
button[aria-pressed=true] { background: var(--accent); color: #fff; border-color: var(--accent); }
.grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 12px; }
@media (max-width: 760px) { .grid { grid-template-columns: 1fr; } }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
  padding: 12px; margin-bottom: 12px; }
.card h2 { font-size: 12px; text-transform: uppercase; letter-spacing: .05em;
  color: var(--muted); margin: 0 0 8px; font-weight: 600; }
svg { width: 100%; height: auto; display: block; }
svg text { fill: var(--ink); font-size: 11px; text-anchor: middle; }
svg .empty { fill: var(--hex); stroke: var(--line); }
.stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.stat b { display: block; font-size: 18px; }
.stat span { color: var(--muted); font-size: 12px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { border: 1px solid var(--line); border-radius: 999px; padding: 2px 8px; font-size: 12px; }
.shop { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; }
.shopcard { border: 2px solid var(--line); border-radius: 6px; padding: 6px; text-align: center;
  font-size: 12px; min-height: 40px; }
.bar { display: grid; grid-template-columns: 64px 1fr 34px; gap: 8px; align-items: center;
  font-size: 12px; margin-bottom: 4px; }
.bar .track { background: var(--hex); border-radius: 4px; height: 10px; overflow: hidden; }
.bar .fill { height: 100%; background: var(--hp); }
.bar.you { font-weight: 700; }
.bar.you .fill { background: var(--accent); }
.bar.dead { color: var(--muted); }
.log { list-style: none; padding: 0; margin: 0; max-height: 360px; overflow: auto; font-size: 13px; }
.log li { padding: 4px 0; border-bottom: 1px solid var(--line); }
.log .who { display: inline-block; width: 34px; font-weight: 600; color: var(--muted); }
.log .who.sol { color: var(--c4); }
.log .note { color: var(--muted); font-size: 12px; }
.log details { color: var(--muted); font-size: 12px; margin: 2px 0 0 34px; }
.list { color: var(--muted); font-size: 13px; }
g.unit { cursor: default; }
g.unit:hover polygon { stroke-width: 5; }
.tip { position: fixed; z-index: 10; pointer-events: none; max-width: 240px;
  background: var(--panel); color: var(--ink); border: 1px solid var(--line);
  border-radius: 8px; padding: 8px 10px; font-size: 13px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, .18); }
.tip b { display: block; margin-bottom: 4px; }
.tip ul { margin: 0; padding-left: 16px; }
.tip .list { font-size: 12px; }
</style>
</head>
<body>
<main>
  <h1 id="title"></h1>
  <div class="sub" id="sub"></div>
  <div class="controls">
    <button id="prev" title="previous round (←)">←</button>
    <span class="round" id="round"></span>
    <input type="range" id="slider" min="0" value="0" aria-label="round">
    <button id="next" title="next round (→)">→</button>
    <button id="phase-start" aria-pressed="true" title="planning starts (s)">Start of round</button>
    <button id="phase-end" aria-pressed="false" title="board that fought (f)">Board that fought</button>
  </div>
  <div class="grid">
    <div>
      <div class="card"><h2>Board</h2><div id="board"></div></div>
      <div class="card"><h2>Bench</h2><div id="bench"></div></div>
      <div class="card" id="shop-card"><h2>Shop</h2><div class="shop" id="shop"></div></div>
    </div>
    <div>
      <div class="card"><div class="stats" id="stats"></div></div>
      <div class="card"><h2>Traits</h2><div class="chips" id="traits"></div></div>
      <div class="card"><h2>Item bag</h2><div class="chips" id="items"></div></div>
      <div class="card"><h2>Lobby HP</h2><div id="lobby"></div></div>
    </div>
  </div>
  <div class="card"><h2>This round</h2><ul class="log" id="log"></ul></div>
</main>
<div class="tip" id="tip" hidden></div>
<script type="application/json" id="game">__DATA__</script>
<script>
const GAME = JSON.parse(document.getElementById("game").textContent);
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const costVar = (name) => `var(--c${GAME.costs[name] || 1})`;
const stars = (n) => "★".repeat(n || 0);
let index = 0, phase = "start";
const UNITS = [];  // the units drawn by the last render(), for the hover card

// One pointy-top hex of "radius" R centred on (x, y).
const R = 34, W = Math.sqrt(3) * R;
function hexPath(x, y, r) {
  const pts = [];
  for (let i = 0; i < 6; i++) {
    const a = Math.PI / 180 * (60 * i - 30);
    pts.push(`${(x + r * Math.cos(a)).toFixed(1)},${(y + r * Math.sin(a)).toFixed(1)}`);
  }
  return pts.join(" ");
}
function unitHex(u, x, y) {
  const name = u.name.length > 9 ? u.name.slice(0, 8) + "…" : u.name;
  const dots = u.items.map((_, i) =>
    `<circle cx="${x - (u.items.length - 1) * 5 + i * 10}" cy="${y + 20}" r="3.5" fill="var(--c5)"/>`).join("");
  UNITS.push(u);
  return `<g class="unit" data-u="${UNITS.length - 1}">
    <polygon points="${hexPath(x, y, R - 3)}" fill="var(--hex)" stroke="${costVar(u.name)}" stroke-width="3"/>
    <text x="${x}" y="${y - 6}" style="fill:${costVar(u.name)};font-size:10px">${stars(u.star)}</text>
    <text x="${x}" y="${y + 8}" style="font-size:10px">${esc(name)}</text>${dots}</g>`;
}

// The player's half is combat rows 4-7 (row 4 is the front, drawn on top),
// axial [q, r] -> odd-r offset col = q + (r - (r & 1)) / 2 (engine/hexgrid.py).
function drawBoard(units) {
  const placed = units.filter((u) => Array.isArray(u.hex));
  if (units.length && placed.length < units.length) {
    return `<div class="list">No positions recorded in this game (before D-53):<br>${
      units.map((u) => esc(`${u.name}${stars(u.star)}`)).join(", ")}</div>`;
  }
  const at = {};
  for (const u of placed) {
    const [q, r] = u.hex;
    at[`${r - 4},${q + (r - (r & 1)) / 2}`] = u;
  }
  let cells = "", width = W * 7.5 + 4, height = R * 1.5 * 3 + R * 2 + 4;
  for (let row = 0; row < 4; row++) {
    for (let col = 0; col < 7; col++) {
      const x = W / 2 + 2 + col * W + ((row + 4) & 1 ? W / 2 : 0);
      const y = R + 2 + row * R * 1.5;
      const u = at[`${row},${col}`];
      cells += u ? unitHex(u, x, y) : `<polygon class="empty" points="${hexPath(x, y, R - 3)}"/>`;
    }
  }
  return `<svg viewBox="0 0 ${width.toFixed(0)} ${height.toFixed(0)}" role="img" aria-label="board">${cells}</svg>`;
}
function drawBench(units) {
  let cells = "";
  for (let i = 0; i < 9; i++) {
    const x = W / 2 + 2 + i * W, y = R + 2, u = units[i];
    cells += u ? unitHex(u, x, y) : `<polygon class="empty" points="${hexPath(x, y, R - 3)}"/>`;
  }
  return `<svg viewBox="0 0 ${(W * 9 + 4).toFixed(0)} ${2 * R + 4}" role="img" aria-label="bench">${cells}</svg>`;
}

function render() {
  UNITS.length = 0;
  $("tip").hidden = true;
  const rd = GAME.rounds[index];
  const snap = (phase === "start" ? rd.start : rd.end) || rd.start || rd.end;
  const shown = snap === rd.start ? "start" : "end";
  $("round").textContent = rd.round;
  history.replaceState(null, "", `#${rd.round}/${shown}`);
  $("slider").value = index;
  $("phase-start").setAttribute("aria-pressed", shown === "start");
  $("phase-end").setAttribute("aria-pressed", shown === "end");
  $("phase-start").disabled = !rd.start;
  $("phase-end").disabled = !rd.end;
  $("board").innerHTML = drawBoard(snap.board);
  $("bench").innerHTML = drawBench(snap.bench);
  $("shop-card").style.display = shown === "start" ? "" : "none";
  $("shop").innerHTML = (snap.shop || []).map((s) => {
    if (!s) return `<div class="shopcard list">empty</div>`;
    const name = s.replace(/ \(\d\)$/, "");
    return `<div class="shopcard" style="border-color:${costVar(name)}">${esc(s)}</div>`;
  }).join("");
  const stat = (v, label) => `<div class="stat"><b>${esc(v)}</b><span>${label}</span></div>`;
  $("stats").innerHTML = stat(snap.hp, "HP") + stat(snap.gold, "gold") + stat(snap.level, "level")
    + stat(snap.xp_to_next_level ?? "-", "XP to next") + stat(snap.streak > 0 ? `+${snap.streak}` : snap.streak, "streak")
    + stat(snap.board.length, "on board");
  $("traits").innerHTML = snap.traits.length ? snap.traits.map((t) => `<span class="chip">${esc(t)}</span>`).join("") : `<span class="list">none</span>`;
  $("items").innerHTML = snap.item_bag.length ? snap.item_bag.map((t) => `<span class="chip">${esc(t)}</span>`).join("") : `<span class="list">empty</span>`;
  const lobby = [{seat: "you", hp: snap.hp, level: snap.level, you: true}, ...snap.opponents]
    .sort((a, b) => b.hp - a.hp);
  $("lobby").innerHTML = lobby.map((o) => {
    const pct = Math.max(0, Math.min(100, o.hp));
    return `<div class="bar ${o.you ? "you" : ""} ${o.hp <= 0 ? "dead" : ""}">
      <span>${o.you ? "you" : "seat " + o.seat} · ${o.level}</span>
      <div class="track"><div class="fill" style="width:${pct}%;${pct < 30 && !o.you ? "background:var(--low)" : ""}"></div></div>
      <span>${o.hp}</span></div>`;
  }).join("");
  $("log").innerHTML = rd.log.length ? rd.log.map((l) => `<li><span class="who ${l.who}">${l.who}</span>${esc(l.text)}
      <span class="note">${esc(l.note)}</span>${l.detail ? `<details><summary>reason</summary>${esc(l.detail)}</details>` : ""}</li>`).join("")
    : `<li class="list">no recorded actions</li>`;
}

const r = GAME.result;
$("title").textContent = `${GAME.title} · placement ${r.placement ?? "?"}`;
$("sub").textContent = [`arm ${r.arm ?? "?"}`, `seed ${r.seed ?? "?"}`, `${r.rounds_played ?? "?"} rounds`,
  `status ${r.status ?? "?"}`, r.planner_model && `Sol ${r.planner_model}`, r.executor_model && `Jev ${r.executor_model}`]
  .filter(Boolean).join(" · ");
$("slider").max = GAME.rounds.length - 1;
$("slider").oninput = (e) => { index = +e.target.value; render(); };
const step = (d) => { index = Math.max(0, Math.min(GAME.rounds.length - 1, index + d)); render(); };
$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("phase-start").onclick = () => { phase = "start"; render(); };
$("phase-end").onclick = () => { phase = "end"; render(); };
document.addEventListener("keydown", (e) => {
  if (e.target === $("slider")) return;  // the slider moves itself on arrow keys
  if (e.key === "ArrowLeft") step(-1);
  else if (e.key === "ArrowRight") step(1);
  else if (e.key === "s") { phase = "start"; render(); }
  else if (e.key === "f") { phase = "end"; render(); }
});
// Hovering (or tapping) a unit shows its name, stars, cost and items.
function showTip(e) {
  const g = e.target.closest && e.target.closest("g.unit");
  const tip = $("tip");
  if (!g) { tip.hidden = true; return; }
  const u = UNITS[+g.dataset.u];
  const items = u.items.length
    ? `<ul>${u.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`
    : `<span class="list">no items</span>`;
  tip.innerHTML = `<b>${esc(u.name)} <span style="color:${costVar(u.name)}">${stars(u.star)}</span>
    <span class="list">${GAME.costs[u.name] ? GAME.costs[u.name] + "-cost" : ""}</span></b>${items}`;
  tip.hidden = false;
  const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = `${Math.min(e.clientX + pad, innerWidth - w - 8)}px`;
  tip.style.top = `${e.clientY + pad + h > innerHeight ? e.clientY - h - pad : e.clientY + pad}px`;
}
document.addEventListener("pointermove", showTip);
document.addEventListener("pointerdown", showTip);
document.addEventListener("scroll", () => { $("tip").hidden = true; }, true);

// view.html#4-1/end opens round 4-1 on the board that fought.
const [hashRound, hashPhase] = decodeURIComponent(location.hash.slice(1)).split("/");
index = Math.max(0, GAME.rounds.findIndex((rd) => rd.round === hashRound));
if (hashPhase === "end") phase = "end";
render();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
