"""Tests for the model clients. They never touch the network."""

import json
import runpy
import time
import tomllib
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest

from systft.models import (
    Answer,
    CallContext,
    DecisionClient,
    LlmClient,
    ModelError,
    ModelRateLimited,
    ModelTimeout,
    ReplayMiss,
    Usage,
    _env_value,
    ledger_blocks,
    make_client,
    role_settings,
)
from systft.tracing import Tracer, summarize

ROOT = Path(__file__).resolve().parents[1]
PROBE = json.loads((ROOT / "tests/fixtures/replies/typesafe_probe.json").read_text())
SOL = json.loads((ROOT / "tests/fixtures/replies/openai_probe.json").read_text())
GATEWAY = "https://gateway.example.invalid"


@pytest.fixture(autouse=True)
def fake_keys(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-typesafe-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("OPENAI_ENDPOINT", GATEWAY)


def _transport(response, seen):
    def handle(request):
        seen.append(request)
        return httpx2.Response(200, json=response)

    return httpx2.MockTransport(handle)


def _arm_a():
    return tomllib.loads((ROOT / "configs" / "arm_a.toml").read_text())


def test_arm_a_has_sol_planning_and_jev_executing():
    planner = role_settings(_arm_a()["planner"])
    executor = role_settings(_arm_a()["executor"])
    assert (planner.provider, planner.model) == ("openai", "gpt-6.1-sol")
    assert (planner.effort, planner.max_output_tokens) == ("medium", 16000)
    assert (executor.provider, executor.model) == ("typesafe", "jev-1.14.0")
    assert (executor.timeout_s, executor.max_retries) == (3, 1)
    assert executor.effort is None and executor.max_output_tokens is None


def test_defaults_follow_the_provider():
    jev = role_settings({"model": "jev-1.14.0"})
    assert jev.provider == "typesafe" and jev.api_key_env == "TYPESAFE_API_KEY"
    sol = role_settings({"model": "gpt-6.1-sol"})
    assert (sol.provider, sol.max_retries, sol.base_url) == ("openai", 2, None)


@pytest.mark.parametrize(
    "table",
    [
        {"model": "jev-1.14.0", "timeout": 3},  # mistyped key
        {"model": "jev-1.14.0", "effort": "low"},  # Sol-only key
        {"model": "claude-opus-5-5"},  # no longer a provider
        {"model": "gpt-6.1-sol", "thinking": "adaptive"},
        {"model": "gpt-6.1-sol", "effort": "none"},
        {"model": "gpt-6.1-sol", "provider": "other"},
    ],
)
def test_bad_role_tables_are_refused(table):
    with pytest.raises(ValueError):
        role_settings(table)


def test_make_client_picks_the_backend():
    assert isinstance(make_client(_arm_a()["planner"]), LlmClient)
    assert isinstance(make_client(_arm_a()["executor"]), DecisionClient)


def test_decision_client_sends_the_request_and_parses_the_real_reply():
    seen = []
    client = make_client(
        _arm_a()["executor"], mode="live", transport=_transport(PROBE["response"], seen)
    )
    request = PROBE["request"]
    reply = client.decide(request["state"], request["questions"])

    [sent] = seen
    assert str(sent.url) == PROBE["endpoint"]
    assert sent.headers["authorization"] == "Bearer test-typesafe-key"
    assert json.loads(sent.content) == request
    assert reply.answers["action"].value == "1"
    assert reply.answers["action"].probabilities["1"] == 0.86
    assert reply.answers["replan_0"] == Answer(type="noul", value=0.01)
    assert reply.usage == Usage(375, 58, 0, 0)
    assert reply.model_resolved == "jev-1.14.0" and reply.usd_reported is None


SCHEMA = SOL["request"]["response_format"]["json_schema"]["schema"]


def test_llm_client_sends_the_request_and_parses_the_real_reply():
    seen = []
    client = make_client(
        _arm_a()["planner"], mode="live", transport=_transport(SOL["response"], seen)
    )
    reply = client.call("Pick one option.", "0 or 1?", SCHEMA, "pick")

    [sent] = seen
    assert str(sent.url) == GATEWAY + SOL["path"]
    assert sent.headers["api-key"] == "test-openai-key"
    assert "authorization" not in sent.headers
    body = json.loads(sent.content)
    assert body.pop("prompt_cache_key").startswith("systft-")
    assert body == {
        "model": "gpt-6.1-sol",
        "messages": [
            {"role": "developer", "content": "Pick one option."},
            {"role": "user", "content": "0 or 1?"},
        ],
        "reasoning_effort": "medium",
        "max_completion_tokens": 16000,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "pick", "strict": True, "schema": SCHEMA},
        },
    }
    assert reply.data["choice"] == 1
    assert reply.message == SOL["response"]["choices"][0]["message"]
    assert reply.usage == Usage(70, 59, 0, 0, 10)
    assert reply.finish_reason == "stop"
    assert reply.model_resolved == "gpt-6.1-sol-2026-09-29"


def _sol_reply(content="{}", refusal=None, finish="stop", **usage):
    response = json.loads(json.dumps(SOL["response"]))
    response["choices"][0]["message"].update(content=content, refusal=refusal)
    response["choices"][0]["finish_reason"] = finish
    response["usage"].update(usage)
    return response


def test_cached_tokens_are_moved_out_of_tokens_in():
    response = _sol_reply(
        prompt_tokens=2473,
        prompt_tokens_details={"cached_tokens": 2400, "cache_write_tokens": 70},
    )
    client = make_client(
        _arm_a()["planner"], mode="live", transport=_transport(response, [])
    )
    usage = client.call("i", "x").usage
    assert (usage.tokens_in, usage.tokens_cache_read) == (3, 2400)
    assert usage.tokens_cache_write == 70


def test_llm_trace_labels_plan_calls_without_changing_the_request(tmp_path):
    seen = []
    with Tracer(tmp_path, "test") as tracer:
        client = make_client(
            _arm_a()["planner"],
            mode="live",
            transport=_transport(SOL["response"], seen),
            role="planner",
            tracer=tracer,
        )
        client.call("i", "x", SCHEMA, "plan", CallContext("4-1", 20))

    event = json.loads((tmp_path / "trace.jsonl").read_text())
    assert event["round"] == "4-1"
    assert event["payload"]["schema_name"] == "plan"
    request = json.loads(seen[0].content)
    assert request["response_format"]["json_schema"]["name"] == "plan"


def test_a_cut_off_reply_has_no_data():
    response = _sol_reply(content='{"choice": ', finish="length")
    client = make_client(
        _arm_a()["planner"], mode="live", transport=_transport(response, [])
    )
    reply = client.call("i", "x", SCHEMA)
    assert reply.data is None and reply.finish_reason == "length"


@pytest.mark.parametrize("url", ["", "http://gateway.example.invalid"])
def test_sol_needs_a_configured_https_address(monkeypatch, url):
    monkeypatch.setenv("OPENAI_ENDPOINT", url)
    monkeypatch.setattr("systft.models.REPO_ROOT", Path("/nonexistent"))
    seen = []
    client = make_client(
        _arm_a()["planner"], mode="live", transport=_transport({}, seen)
    )
    with pytest.raises(RuntimeError):
        client.call("i", "x")
    assert not seen


def test_api_key_comes_from_the_environment_then_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text('# note\nexport TYPESAFE_API_KEY="from-file"\n')
    assert _env_value("TYPESAFE_API_KEY", env_file) == "test-typesafe-key"
    monkeypatch.delenv("TYPESAFE_API_KEY")
    assert _env_value("TYPESAFE_API_KEY", env_file) == "from-file"
    assert _env_value("OTHER_KEY", env_file) is None


def test_ledger_blocks_put_the_stable_prefix_first():
    ledger = "# Game ledger\n\nsheet\n\n## Current plan\n\nNo plan yet.\n"
    prefix, rest = ledger_blocks(ledger)
    assert rest["text"].startswith("## Current plan")
    assert prefix["text"] + rest["text"] == ledger
    assert prefix["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert "prompt_cache_breakpoint" not in rest
    assert ledger_blocks("no heading") == [{"type": "text", "text": "no heading"}]


def test_the_cache_key_depends_only_on_the_instructions():
    client = make_client(_arm_a()["planner"])

    def key(instructions, input):
        return client.request_body(instructions, input)["prompt_cache_key"]

    assert key("a", "round 1") == key("a", "round 2")
    assert key("a", "round 1") != key("b", "round 1")


def _call(client, **kwargs):
    if isinstance(client, DecisionClient):
        request = PROBE["request"]
        return client.decide(request["state"], request["questions"], **kwargs)
    return client.call("You plan.", "x", **kwargs)


BACKENDS = [("planner", SOL["response"]), ("executor", PROBE["response"])]


def _traced(tmp_path, role, replies, **table):
    """A client whose transport gives each reply in turn: (status, body)."""
    queue = list(replies)
    slept = []

    def handle(request):
        status, body = queue.pop(0)
        return httpx2.Response(status, json=body)

    tracer = Tracer(tmp_path, "g")
    client = make_client(
        {**_arm_a()[role], **table},
        mode="live",
        transport=httpx2.MockTransport(handle),
        role=role,
        tracer=tracer,
        sleep=slept.append,
    )
    return client, slept


def _payloads(tmp_path):
    lines = (tmp_path / "trace.jsonl").read_text().splitlines()
    return [json.loads(line)["payload"] for line in lines]


@pytest.mark.parametrize(("role", "good"), BACKENDS)
def test_429_then_200_gives_one_retry_and_one_ok(tmp_path, role, good):
    client, slept = _traced(tmp_path, role, [(429, {}), (200, good)])
    reply = _call(client, context=CallContext("2-1", 20.0))

    retry, ok = _payloads(tmp_path)
    assert (retry["outcome"], retry["reason"]) == ("retry", "rate_limited")
    assert ok["outcome"] == "ok" and ok["role"] == role
    assert ok["tokens_in"] == reply.usage.tokens_in > 0
    assert ok["tokens_out"] == reply.usage.tokens_out > 0
    assert ok["tokens_reasoning"] == reply.usage.tokens_reasoning
    assert len(slept) == 1
    summary = summarize(tmp_path / "trace.jsonl")
    assert summary["model_calls"] == {role: 2} and summary["retries"] == 1


@pytest.mark.parametrize(
    ("statuses", "error", "outcomes"),
    [
        ([429, 429], ModelRateLimited, ["retry", "rate_limited"]),
        ([529, 500], ModelError, ["retry", "error"]),
        ([400], ModelError, ["error"]),
    ],
)
def test_failures_give_typed_errors(tmp_path, statuses, error, outcomes):
    client, _ = _traced(tmp_path, "executor", [(s, {}) for s in statuses])
    with pytest.raises(error):
        _call(client)
    assert [p["outcome"] for p in _payloads(tmp_path)] == outcomes


@pytest.mark.parametrize(
    ("role", "body"),
    [
        ("executor", {"model": "jev-1.14.0"}),  # fields missing
        ("planner", _sol_reply(content=None, refusal="No.")),
        ("planner", _sol_reply(finish="content_filter")),
        ("planner", {**SOL["response"], "choices": []}),
    ],
)
def test_unusable_replies_are_errors(tmp_path, role, body):
    client, _ = _traced(tmp_path, role, [(200, body)])
    with pytest.raises(ModelError):
        _call(client)
    assert [p["outcome"] for p in _payloads(tmp_path)] == ["error"]


@pytest.mark.parametrize(("role", "good"), BACKENDS)
def test_a_slow_reply_raises_model_timeout(tmp_path, role, good):
    def slow(request):
        time.sleep(1.0)
        return httpx2.Response(200, json=good)

    tracer = Tracer(tmp_path, "g")
    client = make_client(
        {**_arm_a()[role], "timeout_s": 0.2},
        mode="live",
        transport=httpx2.MockTransport(slow),
        role=role,
        tracer=tracer,
    )
    start = time.perf_counter()
    with pytest.raises(ModelTimeout):
        _call(client)
    assert time.perf_counter() - start < 0.9
    assert [p["outcome"] for p in _payloads(tmp_path)] == ["timeout"]


def test_a_missing_key_is_not_a_model_error(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY")
    monkeypatch.setattr("systft.models.REPO_ROOT", Path("/nonexistent"))
    client = make_client(_arm_a()["executor"], mode="live")
    with pytest.raises(RuntimeError, match="TYPESAFE_API_KEY"):
        _call(client)


SAMPLES = runpy.run_path(str(ROOT / "scripts" / "record_fixtures.py"))["SAMPLES"]


@pytest.mark.parametrize("role", ["planner", "executor"])
def test_the_committed_recordings_replay(role):
    client = make_client(_arm_a()[role])
    assert client.mode == "replay"  # forced by conftest.py
    method, arguments = SAMPLES[role]
    reply = getattr(client, method)(**arguments)
    assert reply.usage.tokens_in > 0 and reply.model_resolved


@pytest.mark.parametrize(("role", "good"), BACKENDS)
def test_record_then_replay_returns_the_same_reply(tmp_path, monkeypatch, role, good):
    table = _arm_a()[role]
    recorder = make_client(
        table,
        mode="record",
        fixtures_dir=tmp_path,
        transport=_transport(good, []),
    )
    recorded = _call(recorder)

    # Replay needs neither a key nor an address.
    for name in ("OPENAI_API_KEY", "OPENAI_ENDPOINT", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(name)
    player = make_client(table, mode="replay", fixtures_dir=tmp_path)
    replayed = _call(player)
    assert replayed.latency_s == pytest.approx(recorded.latency_s, abs=0.001)
    assert replace(replayed, latency_s=0) == replace(recorded, latency_s=0)
    [saved] = tmp_path.iterdir()
    assert "test-" not in saved.read_text()  # no key in the recording


def test_a_replay_miss_raises_and_sends_nothing(tmp_path):
    seen = []
    client = make_client(
        _arm_a()["executor"],
        fixtures_dir=tmp_path,
        transport=_transport({}, seen),
    )
    with pytest.raises(ReplayMiss):
        _call(client)
    assert not seen


def test_option_order_is_part_of_the_key(tmp_path):
    def decide(mode, criteria):
        client = make_client(
            _arm_a()["executor"],
            mode=mode,
            fixtures_dir=tmp_path,
            transport=_transport(PROBE["response"], []),
        )
        question = {"type": "choice", "instructions": "?", "criteria": criteria}
        return client.decide("s", {"action": question})

    decide("record", {"0": "a", "1": "b"})
    decide("replay", {"0": "a", "1": "b"})
    with pytest.raises(ReplayMiss):
        decide("replay", {"1": "b", "0": "a"})


def test_an_unknown_mode_is_refused(monkeypatch):
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "replya")
    with pytest.raises(ValueError, match="SYSTFT_MODEL_MODE"):
        make_client(_arm_a()["executor"])
