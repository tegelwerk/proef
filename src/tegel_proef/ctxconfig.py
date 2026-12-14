"""How much of the paper the model sees with each request: ``proef-context.yaml``.

An ordinary file of the paper, next to ``proef-style.md``: edit it in the
editor or on the Paper page, and it is versioned with the paper. Missing keys
take their defaults; values out of range are clamped, unknown keys ignored.
"""

from __future__ import annotations

import copy
from typing import Any

import yaml

from .projects import Project

CONFIG_FILE = "proef-context.yaml"

# name: (default, minimum, maximum) for numbers; booleans and strings have no range
DEFAULTS: dict[str, dict[str, Any]] = {
    "model": {"edits": ""},
    "house_style": {"enabled": True},
    "map": {"enabled": True, "max_chars": 16000},
    "summaries": {"enabled": True, "model": "", "section_words": 90, "paper_words": 220},
    "focus": {"enabled": True, "around_chars": 12000},
    "source_window": {"lines": 6},
    "regions": {"context_chars": 800},
    "decisions": {"count": 8},
    "inbox": {"material_chars": 360000},
    "repeats": {"enabled": True, "check_with_model": True, "max": 30, "model": ""},
    "rules": {
        "auto": True,
        "model": "",
        "max_per_section": 6,
        "sentence_words": 40,
        "echoes": True,
        "mute_after": 4,
        "mute_below_percent": 25,
    },
    "suggestions": {"max_open": 12},
    "llm_log": {"enabled": True, "keep": 300},
    "consistency": {"plain": True, "model": "", "max_flags": 10, "max_chars": 300000},
    "sweep": {
        "auto": True,
        "every": 10,
        "follow_ups": True,
        "rules": True,
        "max_follow_ups": 20,
        "max_rules": 2,
        "max_learned": 10,
        "settle_after": 2,
        "max_chars": 300000,
        "model": "",
    },
    # whole-paper passes (Review -> Full-paper passes): consistency, mock review, your own
    "passes": {
        "model": "",
        "max_chars": 400000,
        "max_pdf_mb": 20,
        "max_output_tokens": 16000,
        "timeout_s": 900,  # a whole paper in and a long report out: minutes, not the router's 120 s
        "retries": 0,  # a retry sends the whole paper again
    },
}
RANGES: dict[tuple[str, str], tuple[int, int]] = {
    ("map", "max_chars"): (0, 200000),
    ("summaries", "section_words"): (20, 400),
    ("summaries", "paper_words"): (50, 1000),
    ("focus", "around_chars"): (500, 200000),
    ("source_window", "lines"): (1, 200),
    ("regions", "context_chars"): (0, 20000),
    ("decisions", "count"): (0, 50),
    ("inbox", "material_chars"): (1000, 2000000),
    ("repeats", "max"): (1, 200),
    ("rules", "max_per_section"): (1, 30),
    ("rules", "sentence_words"): (0, 200),
    ("rules", "mute_after"): (1, 100),
    ("rules", "mute_below_percent"): (0, 100),
    ("consistency", "max_flags"): (1, 50),
    ("consistency", "max_chars"): (10000, 2000000),
    ("passes", "max_chars"): (10000, 2000000),
    ("passes", "max_pdf_mb"): (1, 100),
    ("passes", "max_output_tokens"): (1000, 64000),
    ("passes", "timeout_s"): (60, 3600),
    ("passes", "retries"): (0, 3),
    ("sweep", "every"): (1, 500),
    ("sweep", "max_follow_ups"): (0, 100),
    ("sweep", "max_rules"): (0, 10),
    ("sweep", "max_learned"): (0, 100),
    ("sweep", "settle_after"): (1, 20),
    ("suggestions", "max_open"): (1, 500),
    ("llm_log", "keep"): (10, 10000),
    ("sweep", "max_chars"): (10000, 2000000),
}

TEMPLATE = """# What the model is told about this paper with each request (proef).
# Edit here or under Paper -> Context. Missing keys take their defaults.

model:
  edits: "{model[edits]}"               # router alias that proposes edits (empty: the router's default);
                             # a browser can still pick another one in Settings

house_style:
  enabled: {house_style[enabled]}        # send proef-style.md

map:
  enabled: {map[enabled]}        # outline, figures, equations, macros, bibliography
  max_chars: {map[max_chars]}     # the bibliography is cut first

summaries:
  enabled: {summaries[enabled]}        # a summary of the paper and of each section
  model: "{summaries[model]}"              # router alias that writes them (empty: the router's choice)
  section_words: {summaries[section_words]}
  paper_words: {summaries[paper_words]}

focus:
  enabled: {focus[enabled]}        # name the passage's section and send its text, passage marked
  around_chars: {focus[around_chars]}  # a longer section sends the paragraphs around the passage

source_window:
  lines: {source_window[lines]}             # numbered source lines either side of a passage (edits come from these)

regions:
  context_chars: {regions[context_chars]}     # text before and after a section or region being rewritten

decisions:
  count: {decisions[count]}             # recent accepted or rejected edits the model sees

inbox:
  material_chars: {inbox[material_chars]}  # longer Inbox material is condensed first

llm_log:                     # every model call, as sent and received (Paper -> Model calls); local only
  enabled: {llm_log[enabled]}
  keep: {llm_log[keep]}                # the newest calls kept

suggestions:
  max_open: {suggestions[max_open]}            # background checks pause while this many suggestions are open

repeats:                     # after an accepted edit, the same change elsewhere in the paper
  enabled: {repeats[enabled]}
  check_with_model: {repeats[check_with_model]}  # one fast model call keeps only places where it reads right
  max: {repeats[max]}                 # suggestions per accepted edit
  model: "{repeats[model]}"              # router alias for the check (empty: fast, else the paper's edit model)

rules:                       # house-style rules (proef-style.md) and plain checks, on changed sections
  auto: {rules[auto]}           # after a compile, check the sections that changed
  model: "{rules[model]}"              # router alias (empty: the paper's edit model)
  max_per_section: {rules[max_per_section]}
  sentence_words: {rules[sentence_words]}        # flag longer sentences (0: off)
  echoes: {rules[echoes]}         # flag a word repeated in a sentence or the next one
  mute_after: {rules[mute_after]}           # a rule mutes itself after this many dismissals...
  mute_below_percent: {rules[mute_below_percent]}  # ...if it was kept less often than this

consistency:                 # across the paper
  plain: {consistency[plain]}          # after each compile: figures never referenced, missing labels, acronyms
  model: "{consistency[model]}"              # numbers and claims, on request (empty: the paper's edit model)
  max_flags: {consistency[max_flags]}
  max_chars: {consistency[max_chars]}     # of the paper's source sent

sweep:                       # look over recent changes (Review): follow-ups elsewhere, house-style rules
  auto: {sweep[auto]}           # by itself, every so many accepted edits
  every: {sweep[every]}
  follow_ups: {sweep[follow_ups]}
  rules: {sweep[rules]}
  max_follow_ups: {sweep[max_follow_ups]}
  max_rules: {sweep[max_rules]}             # new rules per look
  max_learned: {sweep[max_learned]}          # learning stops once this many rules are learned
  settle_after: {sweep[settle_after]}          # ...or after this many looks in a row with no new rule kept
  max_chars: {sweep[max_chars]}     # of the paper's source sent with the changes
  model: "{sweep[model]}"              # router alias (empty: the paper's edit model)
"""


def _coerce(group: str, key: str, value: Any, default: Any) -> Any:
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, int):
        try:
            n = int(value)
        except (TypeError, ValueError):
            return default
        lo, hi = RANGES.get((group, key), (n, n))
        return max(lo, min(hi, n))
    return "" if value is None else str(value).strip()


def normalise(data: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out = copy.deepcopy(DEFAULTS)
    for group, keys in (data or {}).items():
        if group not in out or not isinstance(keys, dict):
            continue
        for key, value in keys.items():
            if key in out[group]:
                out[group][key] = _coerce(group, key, value, DEFAULTS[group][key])
    return out


def load(p: Project) -> dict[str, dict[str, Any]]:
    f = p.root / CONFIG_FILE
    if not f.is_file():
        return copy.deepcopy(DEFAULTS)
    try:
        return normalise(yaml.safe_load(f.read_text()) or {})
    except yaml.YAMLError:
        return copy.deepcopy(DEFAULTS)


def render(cfg: dict[str, dict[str, Any]]) -> str:
    def fmt(v: Any) -> Any:
        return str(v).lower() if isinstance(v, bool) else v

    return TEMPLATE.format(**{g: {k: fmt(v) for k, v in keys.items()} for g, keys in cfg.items()})


def save(p: Project, data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    cfg = normalise(data)
    (p.root / CONFIG_FILE).write_text(render(cfg))
    return cfg


def problems(p: Project) -> list[str]:
    """What is wrong with the file as written (it still loads, with defaults)."""
    f = p.root / CONFIG_FILE
    if not f.is_file():
        return []
    try:
        data = yaml.safe_load(f.read_text()) or {}
    except yaml.YAMLError as e:
        return [f"{CONFIG_FILE} is not valid YAML, so the defaults are used: {e}"]
    out = []
    for group, keys in data.items() if isinstance(data, dict) else []:
        if group not in DEFAULTS:
            out.append(f"unknown section {group!r}")
        elif isinstance(keys, dict):
            out += [f"unknown key {group}.{k}" for k in keys if k not in DEFAULTS[group]]
    return out
