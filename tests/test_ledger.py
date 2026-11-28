from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from systft.ledger import Ledger, Plan


def _plan(round_id="2-1"):
    return Plan(17, round_id, {"3-2": 6}, {"4-1": 10}, ["Braum"], None, [], [], "Build frontline.")


def test_versions_are_assigned_safely_and_plan_data_is_copied():
    ledger = Ledger()
    plan = _plan()
    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(lambda _: ledger.write_plan(plan, "2-1").version, range(20)))

    assert sorted(versions) == list(range(1, 21))
    assert [plan.version for plan in ledger.plans] == list(range(1, 21))
    plan.target_units.clear()
    ledger.plans[-1].level_targets.clear()
    assert ledger.plans[-1].target_units == ["Braum"]
    assert ledger.plans[-1].level_targets == {"3-2": 6}


def test_stale_plan_and_journal_are_saved(tmp_path):
    ledger = Ledger()
    ledger.write_plan(_plan(), "2-1", reason="Use the early shop.")
    result = ledger.write_plan(replace(_plan(), notes="Keep rolling."), "2-2")
    assert result.late
    assert "arrived late in 2-2" in ledger.render()
    assert ledger.journal[0].reason == "Use the early shop."

    path = tmp_path / "arm-a" / "5" / "ledger.md"
    ledger.save(path)
    saved = path.read_text()
    assert "Version 1" in saved and "Version 2" in saved
    assert "Use the early shop." in saved


def test_prompt_prefix_and_size_over_35_rounds():
    ledger = Ledger("Champion and item reference.\n" * 40)
    prefix = ledger.render().split("## Current plan")[0]
    line = "Kept a two-star frontline, moved the carry to the back, banked gold for the next round."
    for round_index in range(35):
        round_id = f"{round_index // 7 + 1}-{round_index % 7 + 1}"
        ledger.write_plan(_plan(round_id), round_id)
        ledger.append_round(round_id, line)
        assert ledger.render().startswith(prefix)
    ledger.flag_replan("Lost the carry.")
    prompt = ledger.render()
    assert len(prompt) / 4 < 4000
    assert prompt.count(line) == 35
    assert "Version 34" not in prompt
    assert ledger.take_replan() == "Lost the carry."
    assert ledger.replan is None
