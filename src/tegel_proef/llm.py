"""The LLM behind edit proposals: a LiteLLM Router configured from YAML.

router.yaml names model aliases the editor asks for ("frontier", "fast") and
what each maps to; keys come from the environment, never from the file:

    default: frontier
    model_list:
      - model_name: frontier
        litellm_params:
          model: anthropic/claude-sonnet-4-5
          api_key: os.environ/ANTHROPIC_API_KEY
      - model_name: fast
        litellm_params:
          model: openai/gpt-4o-mini
          api_key: os.environ/OPENAI_API_KEY
    router_settings:
      num_retries: 2
      timeout: 120
    prompt_caching: true    # cache the stable prefix (rules, style, paper map); false to turn off

Two aliases with the same model_name are load-balanced and fail over, as
LiteLLM's Router does. A LiteLLM proxy works the same way: point an alias at
``litellm_proxy/<model>`` with ``api_base``.

``mock`` instead of a file gives a stand-in that proposes nothing, for
trying the editor without a key.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

Complete = Callable[[list[dict[str, Any]]], str]


class Completer:
    """A callable that sends messages and returns the reply text; ``calls``
    keeps the token usage of each call (prompt, completion, cached)."""

    def __init__(self, fn: Callable[..., Any]):
        self._fn = fn
        self.calls: list[dict[str, Any]] = []
        # what went out and came back on the last call, exactly (for the model-call log)
        self.last_exchange: dict[str, Any] | None = None

    def __call__(self, messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        self.last_exchange = None
        res = self._fn(messages, max_tokens=max_tokens) if max_tokens else self._fn(messages)
        text, usage = res[0], res[1]
        if len(res) > 2:
            self.last_exchange = res[2]
        self.calls.append(usage)
        return text


def _usage(r: Any) -> dict[str, Any]:
    u = getattr(r, "usage", None)
    if u is None:
        return {}
    details = getattr(u, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details is not None else None
    if cached is None:
        cached = getattr(u, "cache_read_input_tokens", None)
    return {
        "prompt_tokens": getattr(u, "prompt_tokens", None),
        "completion_tokens": getattr(u, "completion_tokens", None),
        "cached_tokens": cached or 0,
        "cache_write_tokens": getattr(u, "cache_creation_input_tokens", None) or 0,
    }


def strip_cache_control(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Plain messages: cache markers dropped, and text blocks joined back into a
    string, the form every OpenAI-compatible server accepts."""
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            if all(isinstance(b, dict) and b.get("type") == "text" for b in c):
                c = "\n\n".join(str(b.get("text", "")) for b in c)
            else:
                c = [{k: v for k, v in b.items() if k != "cache_control"} for b in c]
        out.append({**m, "content": c})
    return out


_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


def strip_thinking(text: str) -> str:
    """Reasoning models served by vLLM may put their reasoning inline."""
    text = _THINK.sub("", text)
    if "</think>" in text:  # an opening tag added by the chat template
        text = text.split("</think>", 1)[1]
    return text.lstrip()


class LLMError(RuntimeError):
    pass


class MockLLM:
    aliases = ["mock"]
    default = "mock"
    caching = False

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "mock", "aliases": [{"alias": "mock", "model": "none (no edits proposed)"}]}

    def summary_completer(self) -> None:
        return None  # the mock writes no summaries

    def completer(
        self, alias: str | None = None, timeout: float | None = None, retries: int | None = None
    ) -> Completer:
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> tuple[str, dict[str, Any]]:
            said = str(messages[-1]["content"]).split("\n", 1)[0]
            return json.dumps({"edits": [], "note": f"mock model: no edit proposed for {said}"}), {}

        return Completer(complete)


class RouterLLM:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        models = config.get("model_list") or []
        if not models:
            raise LLMError("router config has no model_list")
        self.aliases = list(dict.fromkeys(m["model_name"] for m in models))
        self.default = config.get("default") or self.aliases[0]
        # Anthropic-style prompt caching of the stable prefix (rules, style, paper map);
        # other providers ignore the markers or cache automatically
        self.caching = bool(config.get("prompt_caching", True))
        # reasoning models spend output tokens thinking before they answer: this many are
        # added to every explicit output limit (the server's own maximum still applies)
        self.headroom = int(config.get("reasoning_headroom", 0) or 0)
        if self.default not in self.aliases:
            raise LLMError(f"default {self.default!r} is not one of the aliases {self.aliases}")
        self._router: Any = None

    @classmethod
    def from_file(cls, path: str | Path) -> RouterLLM:
        return cls(yaml.safe_load(Path(path).read_text()) or {})

    def router(self) -> Any:
        if self._router is None:
            try:
                from litellm import Router
            except ImportError as e:  # pragma: no cover - depends on the install
                raise LLMError('litellm is not installed: pip install -e ".[llm]"') from e
            self._router = Router(model_list=self.config["model_list"], **(self.config.get("router_settings") or {}))
        return self._router

    def describe(self) -> dict[str, Any]:
        rows = [
            {"alias": m["model_name"], "model": m.get("litellm_params", {}).get("model", "?")}
            for m in self.config["model_list"]
        ]
        return {"mock": False, "default": self.default, "aliases": rows, "prompt_caching": self.caching}

    def summary_completer(self) -> Completer:
        """Section and paper summaries: the router's summary_alias, else fast, else the default."""
        alias = self.config.get("summary_alias") or ("fast" if "fast" in self.aliases else self.default)
        return self.completer(alias)

    def completer(
        self, alias: str | None = None, timeout: float | None = None, retries: int | None = None
    ) -> Completer:
        """``timeout`` (seconds) and ``retries`` override router_settings for this
        completer's calls: a whole-paper pass needs longer than an edit, and a retry
        would send the whole paper again."""
        name = alias or self.default
        if name not in self.aliases:
            raise LLMError(f"unknown model alias {name!r}; have {self.aliases}")

        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> tuple[Any, ...]:
            msgs = messages if self.caching else strip_cache_control(messages)
            extra: dict[str, Any] = {"max_tokens": max_tokens + self.headroom} if max_tokens else {}
            if timeout is not None:
                extra["timeout"] = timeout
            if retries is not None:
                extra["num_retries"] = retries
            r = self.router().completion(model=name, messages=msgs, temperature=0, **extra)
            msg = r.choices[0].message
            raw = str(msg.content or "")
            exchange = {
                "sent": msgs,
                "params": {"model": name, "temperature": 0, **extra},
                "served_by": getattr(r, "model", None),
                "raw": raw,
                "reasoning": getattr(msg, "reasoning_content", None),
                "finish_reason": getattr(r.choices[0], "finish_reason", None),
            }
            return strip_thinking(raw), {"alias": name, **_usage(r)}, exchange

        return Completer(complete)


def load(spec: str | None) -> MockLLM | RouterLLM:
    """``None`` or ``mock`` -> MockLLM; otherwise a router YAML path."""
    if not spec or spec == "mock":
        return MockLLM()
    return RouterLLM.from_file(spec)
