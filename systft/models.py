"""Model clients for the two providers (D-07, D-27, D-36).

``make_client`` turns a role table from an arm config into an ``LlmClient``
(Sol, a Chat Completions model on an Azure-style gateway) or a
``DecisionClient`` (TypeSafe's Jev). Both use plain HTTPS and share timeouts,
retries and tracing (D-37): every attempt emits one ``model_call`` event with
the payload in ``systft.tracing``.
"""

import hashlib
import json
import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

import httpx2

from systft.tracing import TraceEvent, Tracer

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "replies"
MODE_ENV = "SYSTFT_MODEL_MODE"
_MODES = ("live", "record", "replay")

OPENAI = "openai"
TYPESAFE = "typesafe"

_DEFAULTS = {
    OPENAI: {
        "base_url": None,  # else OPENAI_ENDPOINT; never a built-in address (D-36)
        "api_key_env": "OPENAI_API_KEY",
        "effort": "medium",
        "max_output_tokens": 16000,
        "timeout_s": 60.0,
        "max_retries": 2,
    },
    TYPESAFE: {
        "base_url": "https://api.typesafe.ai",
        "api_key_env": "TYPESAFE_API_KEY",
        "effort": None,
        "max_output_tokens": None,
        "timeout_s": 3.0,
        "max_retries": 1,
    },
}
_MODEL_PREFIXES = {"gpt-": OPENAI, "jev-": TYPESAFE}
_OPENAI_ONLY = ("effort", "max_output_tokens")
_EFFORTS = ("low", "medium", "high", "xhigh")
_API_VERSION = "2025-04-01-preview"
_LEDGER_SPLIT = "## Current plan"  # the stable part of Ledger.render() ends here


@dataclass(frozen=True)
class RoleSettings:
    """One role's model settings, with defaults filled in (D-33)."""

    provider: str
    model: str
    prompt: str | None
    base_url: str | None
    api_key_env: str
    effort: str | None
    max_output_tokens: int | None
    timeout_s: float
    max_retries: int


def role_settings(table: dict) -> RoleSettings:
    """Read a ``[planner]`` or ``[executor]`` table, refusing anything unexpected."""
    unknown = set(table) - {field.name for field in fields(RoleSettings)}
    if unknown:
        raise ValueError(f"unknown role settings: {sorted(unknown)}")
    model = table["model"]
    provider = table.get("provider") or next(
        (p for prefix, p in _MODEL_PREFIXES.items() if model.startswith(prefix)), None
    )
    if provider not in _DEFAULTS:
        raise ValueError(f"unknown provider {provider!r} for model {model!r}")
    if provider == TYPESAFE:
        extra = [key for key in _OPENAI_ONLY if key in table]
        if extra:
            raise ValueError(f"{extra} don't apply to a {TYPESAFE} role")
    values = {**_DEFAULTS[provider], "prompt": None, **table, "provider": provider}
    if provider == OPENAI and values["effort"] not in _EFFORTS:
        raise ValueError(f"effort must be one of {_EFFORTS}: {values['effort']!r}")
    return RoleSettings(**values)


@dataclass(frozen=True)
class Usage:
    tokens_in: int  # excluding cache reads and writes
    tokens_out: int
    tokens_cache_read: int = 0
    tokens_cache_write: int = 0
    tokens_reasoning: int = 0  # already counted in tokens_out


@dataclass(frozen=True)
class LlmReply:
    text: str
    data: dict | None  # the reply parsed as a JSON object, if it is one
    message: dict  # send back unchanged to continue the conversation
    usage: Usage
    latency_s: float
    finish_reason: str | None
    model_resolved: str


@dataclass(frozen=True)
class Answer:
    type: str  # "choice", "noul" or "score"
    value: str | float  # the chosen key, the yes probability, or the score
    confidence: float | None = None  # a noul has neither of these
    probabilities: dict[str, float] | None = None


@dataclass(frozen=True)
class DecisionReply:
    answers: dict[str, Answer]
    usage: Usage
    latency_s: float
    model_resolved: str
    usd_reported: float | None = None


class ModelError(Exception):
    """A request that failed for good."""


class ModelAuthError(RuntimeError):
    """The provider rejected the credentials for this arm."""


class ModelTimeout(ModelError):
    pass


class ModelRateLimited(ModelError):
    pass


class ReplayMiss(RuntimeError):
    """No recorded reply for this request. Not a ModelError, so nothing hides it."""


@dataclass(frozen=True)
class CallContext:
    """Where in the game a call happens, for its trace events."""

    round: str = ""
    seconds_left: float | None = None
    schema_name: str | None = None


class _Client:
    def __init__(
        self,
        settings: RoleSettings,
        transport: httpx2.BaseTransport | None = None,
        role: str | None = None,
        tracer: Tracer | None = None,
        sleep: Callable[[float], None] = time.sleep,
        mode: str | None = None,
        fixtures_dir: Path | None = None,
    ) -> None:
        if tracer is not None and role is None:
            raise ValueError("a traced client needs a role")
        self.mode = mode or os.environ.get(MODE_ENV) or "live"
        if self.mode not in _MODES:
            raise ValueError(f"{MODE_ENV} must be one of {_MODES}: {self.mode!r}")
        self.fixtures_dir = Path(fixtures_dir or FIXTURES_DIR)
        self.settings = settings
        self.role = role
        self.tracer = tracer
        self._sleep = sleep
        self._transport = transport
        self._http = None

    def _request(
        self,
        body: dict,
        parse: Callable[[dict, float], "LlmReply | DecisionReply"],
        context: CallContext | None,
    ):
        """Send with a deadline and retries, tracing each attempt."""
        context = context or CallContext()
        for attempt in range(self.settings.max_retries + 1):
            start = time.perf_counter()
            try:
                raw, latency = self._attempt(body)
            except (TimeoutError, httpx2.TimeoutException):
                self._trace(context, "timeout", time.perf_counter() - start)
                raise ModelTimeout(
                    f"{self.settings.model}: no reply in {self.settings.timeout_s} s"
                ) from None
            except httpx2.HTTPStatusError as error:
                latency = time.perf_counter() - start
                status = error.response.status_code
                reason = _retry_reason(status)
                if reason and attempt < self.settings.max_retries:
                    self._trace(context, "retry", latency, reason=reason)
                    self._sleep(min(8.0, 0.5 * 2**attempt) * random.uniform(0.5, 1.5))
                    continue
                limited = status == 429
                self._trace(context, "rate_limited" if limited else "error", latency)
                if status in (401, 403):
                    raise ModelAuthError(
                        f"{self.settings.model}: HTTP {status}"
                    ) from error
                kind = ModelRateLimited if limited else ModelError
                raise kind(
                    f"{self.settings.model}: HTTP {status}: {error.response.text[:500]}"
                ) from error
            except (httpx2.HTTPError, ValueError) as error:
                self._trace(context, "error", time.perf_counter() - start)
                raise ModelError(f"{self.settings.model}: {error}") from error

            try:
                reply = parse(raw, latency)
            except (KeyError, IndexError, TypeError) as error:
                self._trace(context, "error", latency)
                raise ModelError(
                    f"{self.settings.model}: unreadable reply: {error!r}"
                ) from error
            if getattr(reply, "finish_reason", None) in ("refusal", "content_filter"):
                self._trace(context, "error", latency, reply=reply)
                raise ModelError(f"{self.settings.model}: refused the request")
            self._trace(context, "ok", latency, reply=reply)
            return reply

    def _attempt(self, body: dict) -> tuple[dict, float]:
        """One reply and its latency, from the network or a recording (D-38)."""
        provider = self.settings.provider
        # Key order is kept: it can change what a model answers.
        text = json.dumps({"provider": provider, "request": body}, ensure_ascii=False)
        path = self.fixtures_dir / f"{hashlib.sha256(text.encode()).hexdigest()}.json"
        if self.mode == "replay":
            if not path.is_file():
                raise ReplayMiss(
                    f"{self.settings.model}: nothing recorded as {path.name}; "
                    "run scripts/record_fixtures.py"
                )
            record = json.loads(path.read_text(encoding="utf-8"))
            return record["response"], record["latency_s"]
        start = time.perf_counter()
        raw = _within(self.settings.timeout_s, lambda: self._send(body))
        latency = time.perf_counter() - start
        if self.mode == "record":
            record = {
                "provider": provider,
                "request": body,
                "response": raw,
                "latency_s": round(latency, 3),
            }
            self.fixtures_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return raw, latency

    def _trace(
        self,
        context: CallContext,
        outcome: str,
        latency_s: float,
        reply=None,
        reason: str | None = None,
    ) -> None:
        if self.tracer is None:
            return
        usage = reply.usage if reply else Usage(0, 0)
        payload = {
            "model": self.settings.model,
            "role": self.role,
            **asdict(usage),
            "latency_s": round(latency_s, 4),
            "outcome": outcome,
        }
        if reason:
            payload["reason"] = reason
        if context.schema_name is not None:
            payload["schema_name"] = context.schema_name
        if getattr(reply, "usd_reported", None) is not None:
            payload["usd_reported"] = reply.usd_reported
        if getattr(reply, "model_resolved", None):
            payload["model_resolved"] = reply.model_resolved
        self.tracer.emit(
            TraceEvent(
                self.tracer.game_id,
                context.round,
                "model_call",
                self.role,
                time.time(),
                context.seconds_left,
                payload,
            )
        )

    def _post(self, base_url: str, auth: dict[str, str], path: str, body: dict) -> dict:
        if self._http is None:
            if not base_url.startswith("https://"):
                raise RuntimeError(f"{self.settings.model}: base URL must be https")
            self._http = httpx2.Client(
                base_url=base_url,
                headers=auth,
                timeout=self.settings.timeout_s,
                transport=self._transport,
            )
        response = self._http.post(path, json=body)
        response.raise_for_status()
        return response.json()

    def _key(self) -> str:
        key = _env_value(self.settings.api_key_env)
        if not key:
            raise RuntimeError(f"{self.settings.api_key_env} is not set")
        return key

    def _send(self, body: dict) -> dict:
        raise NotImplementedError


def _retry_reason(status: int) -> str | None:
    if status == 429:
        return "rate_limited"
    if status == 529:
        return "overloaded"
    return "server" if status >= 500 else None


def _within(seconds: float, call: Callable[[], dict]) -> dict:
    """Run call(), or raise TimeoutError after this much wall time (D-37)."""
    outcome: list = []

    def run() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # re-raised in the caller's thread
            outcome.append((False, error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not outcome:
        raise TimeoutError
    ok, value = outcome[0]
    if ok:
        return value
    raise value


class LlmClient(_Client):
    def call(
        self,
        instructions: str,
        input: str | list[dict],
        schema: dict | None = None,
        schema_name: str = "reply",
        context: CallContext | None = None,
    ) -> LlmReply:
        """Ask Sol. With a strict ``schema``, the parsed reply is ``data``."""
        body = self.request_body(instructions, input, schema, schema_name)
        if schema is not None:
            context = replace(context or CallContext(), schema_name=schema_name)
        return self._request(body, self._parse, context)

    def request_body(
        self,
        instructions: str,
        input: str | list[dict],
        schema: dict | None = None,
        schema_name: str = "reply",
    ) -> dict:
        if isinstance(input, str):
            input = [{"role": "user", "content": input}]
        body = {
            "model": self.settings.model,
            "messages": [{"role": "developer", "content": instructions}, *input],
            "reasoning_effort": self.settings.effort,
            "max_completion_tokens": self.settings.max_output_tokens,
            # Routes requests with the same stable prefix to the same cache.
            "prompt_cache_key": "systft-"
            + hashlib.sha256(instructions.encode()).hexdigest()[:16],
        }
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            }
        return body

    @staticmethod
    def _parse(raw: dict, latency: float) -> LlmReply:
        choice = raw["choices"][0]
        message = choice["message"]
        text = message.get("content") or ""
        try:
            data = json.loads(text)
        except ValueError:
            data = None  # e.g. cut off at max_output_tokens
        usage = raw["usage"]
        prompt = usage.get("prompt_tokens_details") or {}
        completion = usage.get("completion_tokens_details") or {}
        read = prompt.get("cached_tokens") or 0
        write = prompt.get("cache_write_tokens") or 0
        return LlmReply(
            text=text,
            data=data if isinstance(data, dict) else None,
            message=message,
            usage=Usage(
                usage["prompt_tokens"] - read - write,  # both are inside it
                usage["completion_tokens"],
                read,
                write,
                completion.get("reasoning_tokens") or 0,
            ),
            latency_s=latency,
            finish_reason="refusal"
            if message.get("refusal")
            else choice.get("finish_reason"),
            model_resolved=raw["model"],
        )

    def _send(self, body: dict) -> dict:
        base_url = self.settings.base_url or _env_value("OPENAI_ENDPOINT")
        if not base_url:
            raise RuntimeError("set base_url or OPENAI_ENDPOINT")
        path = (
            f"/openai/deployments/{self.settings.model}/chat/completions"
            f"?api-version={_API_VERSION}"
        )
        return self._post(base_url, {"api-key": self._key()}, path, body)


class DecisionClient(_Client):
    def decide(
        self,
        state: str | dict | list,
        questions: dict[str, dict],
        context: CallContext | None = None,
    ) -> DecisionReply:
        body = self.request_body(state, questions)
        return self._request(body, self._parse, context)

    @staticmethod
    def _parse(raw: dict, latency: float) -> DecisionReply:
        usage = raw["usage"]
        return DecisionReply(
            answers={
                key: Answer(
                    type=answer["type"],
                    value=answer[answer["type"]],
                    confidence=answer.get("confidence"),
                    probabilities=answer.get("probabilities"),
                )
                for key, answer in raw["answers"].items()
            },
            usage=Usage(usage["input_tokens"], usage["output_tokens"]),
            latency_s=latency,
            model_resolved=raw["model"],
            usd_reported=raw.get("meta", {}).get("usage", {}).get("usd_spent"),
        )

    def request_body(
        self, state: str | dict | list, questions: dict[str, dict]
    ) -> dict:
        return {"model": self.settings.model, "state": state, "questions": questions}

    def _send(self, body: dict) -> dict:
        auth = {"Authorization": f"Bearer {self._key()}"}
        return self._post(self.settings.base_url, auth, "/v1/systemone", body)


def ledger_blocks(ledger_text: str) -> list[dict]:
    """Content parts for a rendered ledger, its stable prefix first (D-35).

    The gateway caches the instructions by itself, but a prefix in a user
    message only with a breakpoint on it. Put these before anything that
    changes between calls.
    """
    prefix, found, rest = ledger_text.partition(_LEDGER_SPLIT)
    if not found or not prefix:
        return [{"type": "text", "text": ledger_text}]
    stable = {
        "type": "text",
        "text": prefix,
        "prompt_cache_breakpoint": {"mode": "explicit"},
    }
    return [stable, {"type": "text", "text": found + rest}]


def make_client(role_table: dict, **kwargs) -> LlmClient | DecisionClient:
    """Build the client for a role table; ``kwargs`` go to the client."""
    settings = role_settings(role_table)
    backend = LlmClient if settings.provider == OPENAI else DecisionClient
    return backend(settings, **kwargs)


def _env_value(name: str, env_file: Path | None = None) -> str | None:
    """The variable from the environment, or else from .env (D-34)."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = env_file or REPO_ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, found, value = line.strip().removeprefix("export ").partition("=")
            if found and key.strip() == name:
                return value.strip().strip("\"'") or None
    return None
