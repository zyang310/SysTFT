"""Apply and test the two prompt-only candidates one at a time."""
import json
import subprocess
import sys
import time
from pathlib import Path

import compare
import watch_batch

root = Path(__file__).resolve().parent
base_config = root / "03-component-pass" / "arm_a.toml"
seeds = (root / "dev-cohort.txt").read_text().strip()


def finished(batch):
    path = root / batch / "budget.json"
    while not path.exists():
        time.sleep(2)
    verdict = json.loads(path.read_text())
    if verdict.get("exit_code") != 0 or verdict.get("limit") != "None":
        raise SystemExit(f"{batch} did not complete: {verdict}")
    return verdict


def entry_allowed():
    limit = watch_batch.usage()
    if limit or watch_batch.spend >= 4.90:
        raise SystemExit(f"Jev limit or spending cutoff: {limit}, ${watch_batch.spend:.5f}")


def replace_once(source, before, after):
    text = source.read_text()
    if text.count(before) != 1:
        raise SystemExit(f"Expected one matching block in {source}")
    source.write_text(text.replace(before, after))


def run(*argv):
    subprocess.run([sys.executable, *argv], check=True)


def build():
    run("scripts/build_cheat_sheet.py")
    run("scripts/build_cheat_sheet.py", "--check")


def test_node():
    return ["-m", "pytest", "-q",
            "tests/test_agents.py::test_cheat_sheets_are_current_and_name_every_champion_and_trait"]


def play(batch):
    run(str(root / "watch_batch.py"), batch, seeds, str(base_config))
    return finished(batch)


def level_candidate():
    target = root / "04-level-curve"
    target.mkdir()
    stats = compare.status("03-component-pass")["round_metrics"]
    (target / "predecessor-checkpoints.json").write_text(json.dumps(stats, indent=2) + "\n")
    if stats["4-2"]["mean_level"] is not None and stats["4-2"]["mean_level"] >= 8:
        print("The component cohort already averaged level 8 by 4-2. Skip the curve change.", flush=True)
        return
    path = Path("prompts/strategy_primer.md")
    before = (
        "- Standard curve: level 4 at 2-1, 5 at 2-5, 6 at 3-2, 7 at 3-5 or 4-1, "
        "8 at 4-2, then roll down. A reroll comp built on 1- to 3-cost carries instead "
        "stops at its level (6 or 7) and slow-rolls: from that round, set the roll floor "
        "to 50 and roll only the gold above it."
    )
    after = (
        "- Standard curve reaches level 4 at 2-1, 5 at 2-5, 6 at 3-2, 7 by 3-5 when "
        "affordable and 8 by 4-2. Include the 4-2 target in level_targets. Budget XP "
        "across 4-1 and 4-2, even if leveling costs interest. If level 8 is unaffordable "
        "at 4-2, aim for the first affordable round. Fill new board slots before the "
        "fight. Stay at level 6 or 7 to slow-roll at a 50g floor only with an upgraded "
        "low-cost carry and enough copies to pursue 3-star. Roll earlier at the current "
        "level if you would otherwise lose before reaching 8."
    )
    replace_once(path, before, after)
    build()
    run(*test_node())
    play("04-level-curve")


def trim_candidate():
    target = root / "05-trim-augments"
    target.mkdir()
    test = Path("tests/test_agents.py")
    replace_once(
        test,
        '    assert "Augments" not in json.dumps(jev) and "## Augments by tier" in sol\n',
        '    assert "Augments" not in json.dumps(jev)\n'
        '    assert "## Augments by tier" not in sol\n',
    )
    red = subprocess.run(
        [sys.executable, *test_node()], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    (target / "red-test.log").write_text(red.stdout)
    if red.returncode != 1 or 'assert "## Augments by tier" not in sol' not in red.stdout:
        raise SystemExit("The trim test failed to reproduce a stale augment catalog")
    generator = Path("scripts/build_cheat_sheet.py")
    replace_once(generator, "from collections import defaultdict\n", "")
    replace_once(
        generator,
        "the planner's sheet, with augments by tier,\n"
        "                               the gold and HP rules, the strategy primer",
        "the planner's sheet, with the gold and HP\n"
        "                               rules, the strategy primer",
    )
    source = generator.read_text()
    start, end = source.index("def augments_by_tier()"), source.index("def sol_sheet(")
    generator.write_text(source[:start] + source[end:])
    replace_once(
        generator,
        '    lines += ["", "## Augments by tier", ""]\n'
        '    for tier, names in augments_by_tier().items():\n'
        '        lines.append(f"- {tier.title()} ({len(names)}): {\', \'.join(names)}")\n',
        "",
    )
    build()
    run(*test_node(), "tests/test_agents.py::test_every_pick_sends_the_same_schema")
    play("05-trim-augments")


def main():
    finished("03-component-pass")
    entry_allowed()
    level_candidate()
    entry_allowed()
    trim_candidate()


if __name__ == "__main__":
    main()
