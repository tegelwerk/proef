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

Two aliases with the same model_name are load-balanced and fail over, as
LiteLLM's Router does. A LiteLLM proxy works the same way: point an alias at
``litellm_proxy/<model>`` with ``api_base``.

``mock`` instead of a file gives a stand-in that proposes nothing, for
trying the editor without a key.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

Complete = Callable[[list[dict[str, str]]], str]


class LLMError(RuntimeError):
    pass


class MockLLM:
    aliases = ["mock"]
    default = "mock"

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "mock", "aliases": [{"alias": "mock", "model": "none (no edits proposed)"}]}

    def completer(self, alias: str | None = None) -> Complete:
        def complete(messages: list[dict[str, str]]) -> str:
            said = messages[-1]["content"].split("\n", 1)[0]
            return json.dumps({"edits": [], "note": f"mock model: no edit proposed for {said}"})

        return complete


class RouterLLM:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        models = config.get("model_list") or []
        if not models:
            raise LLMError("router config has no model_list")
        self.aliases = list(dict.fromkeys(m["model_name"] for m in models))
        self.default = config.get("default") or self.aliases[0]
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
        return {"mock": False, "default": self.default, "aliases": rows}

    def completer(self, alias: str | None = None) -> Complete:
        name = alias or self.default
        if name not in self.aliases:
            raise LLMError(f"unknown model alias {name!r}; have {self.aliases}")

        def complete(messages: list[dict[str, str]]) -> str:
            r = self.router().completion(model=name, messages=messages, temperature=0)
            return str(r.choices[0].message.content)

        return complete


def load(spec: str | None) -> MockLLM | RouterLLM:
    """``None`` or ``mock`` -> MockLLM; otherwise a router YAML path."""
    if not spec or spec == "mock":
        return MockLLM()
    return RouterLLM.from_file(spec)
