"""Router behaviour for reasoning models: output headroom, inline reasoning, plain prompts."""

from __future__ import annotations

from pathlib import Path

import pytest

from tegel_proef.llm import RouterLLM, strip_cache_control, strip_thinking

pytest.importorskip("litellm")


def test_strip_thinking():
    assert strip_thinking("<think>a\nb</think>\n<edit>x</edit>") == "<edit>x</edit>"
    assert strip_thinking("reasoning only closed</think> answer") == "answer"
    assert strip_thinking("<text>no thinking</text>") == "<text>no thinking</text>"


def test_plain_prompts_when_caching_is_off():
    msgs = [
        {
            "role": "system",
            "content": [
                {"type": "text", "text": "a"},
                {"type": "text", "text": "b", "cache_control": {"type": "ephemeral"}},
            ],
        }
    ]
    assert strip_cache_control(msgs)[0]["content"] == "a\n\nb"


def test_headroom_and_reasoning_stripped(monkeypatch):
    llm = RouterLLM(
        {
            "default": "m",
            "prompt_caching": False,
            "reasoning_headroom": 1000,
            "model_list": [
                {
                    "model_name": "m",
                    "litellm_params": {
                        "model": "openai/x",
                        "api_key": "k",
                        "mock_response": "<think>hmm</think><text>ok</text>",
                    },
                }
            ],
        }
    )
    seen = {}
    real = llm.router().completion

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    monkeypatch.setattr(llm.router(), "completion", spy)
    out = llm.completer()(
        [{"role": "system", "content": [{"type": "text", "text": "s"}]}, {"role": "user", "content": "u"}],
        max_tokens=500,
    )
    assert out == "<text>ok</text>"
    assert seen["max_tokens"] == 1500
    assert seen["messages"][0]["content"] == "s"


def test_free_router_file_loads():
    llm = RouterLLM.from_file(Path(__file__).parents[1] / "router.cborg-free.yaml")
    assert llm.default == "ultra" and "fast" in llm.aliases and not llm.caching and llm.headroom
    assert all("/lbl/" in m["litellm_params"]["model"] for m in llm.config["model_list"])
    llm.router()  # LiteLLM accepts the settings, fallbacks included
