"""Persistent Opus conversation, scoped to a single bake-off trial.

Used by the Phase C drivers and loom_exec's negotiated-contract loop.
Holds a multi-turn conversation with Anthropic's Opus across two
processes (the planner that drafts the spec, then loom_exec which may
ask Opus to amend a contract). Sessions persist as JSON on disk so
loom_exec can pick up where the driver left off.

Why API-direct (not `claude -p`):
  - `claude -p --no-session-persistence` is stateless. Re-paying input
    tokens for the spec on every amendment defeats the purpose.
  - API-direct lets us mark large turns as cacheable (`cache_control:
    ephemeral`) so amendments cost ~10 % of the cached input.
  - We get explicit control over message history, retries, and timeouts.

Usage:
    sess = OpusSession.create(system_prompt=PLANNER_SYS, model="claude-opus-4-7")
    spec = sess.send("Here is the README... write the spec.", cacheable=True)
    sess.save("/tmp/opus-session.json")

    # Later, in another process:
    sess = OpusSession.load("/tmp/opus-session.json")
    amended = sess.send(
        "Your contract for lib/x.dart omitted `sku`. Emit an amended block.",
    )

The model id is "claude-opus-4-7" by default — Anthropic's most
capable Opus and what the bake-off has standardized on. Override via
LOOM_OPUS_MODEL or the `model=` arg.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_MODEL = "claude-opus-4-7"
DEFAULT_MAX_TOKENS = 8192


def _load_client():
    """Lazy-import so callers without the SDK don't pay at module import."""
    try:
        import anthropic  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "anthropic SDK is required for OpusSession. "
            "Install with `pip install anthropic`."
        ) from e
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Create one at "
            "console.anthropic.com and `export ANTHROPIC_API_KEY=sk-...`."
        )
    return anthropic.Anthropic()


def _content_to_text(content: Any) -> str:
    """Normalize a SDK message-content list into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
            elif hasattr(block, "type") and block.type == "text":
                parts.append(getattr(block, "text", ""))
        return "".join(parts)
    return str(content)


@dataclass
class OpusTurnRecord:
    """Per-turn token + cost accounting."""
    role: str
    content_chars: int
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost_usd: float = 0.0


# Anthropic Opus pricing per million tokens (April 2026 rates).
# Cache-read costs 10% of input; cache-creation costs 125% of input.
OPUS_INPUT_PER_MTOK = 15.0
OPUS_OUTPUT_PER_MTOK = 75.0
OPUS_CACHE_READ_PER_MTOK = 1.5      # 10% of input
OPUS_CACHE_WRITE_PER_MTOK = 18.75   # 125% of input


def _estimate_cost(usage: Any) -> float:
    """Compute cost from a SDK usage object using April 2026 Opus pricing."""
    inp = getattr(usage, "input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    cache_r = getattr(usage, "cache_read_input_tokens", 0) or 0
    cache_c = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (
        inp * OPUS_INPUT_PER_MTOK / 1_000_000
        + out * OPUS_OUTPUT_PER_MTOK / 1_000_000
        + cache_r * OPUS_CACHE_READ_PER_MTOK / 1_000_000
        + cache_c * OPUS_CACHE_WRITE_PER_MTOK / 1_000_000
    )


@dataclass
class OpusSession:
    """A multi-turn Anthropic Messages session that survives across processes."""
    system_prompt: str
    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_MAX_TOKENS
    messages: list[dict] = field(default_factory=list)
    turns: list[OpusTurnRecord] = field(default_factory=list)
    total_cost_usd: float = 0.0

    @classmethod
    def create(
        cls,
        system_prompt: str,
        model: str | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> "OpusSession":
        return cls(
            system_prompt=system_prompt,
            model=model or os.environ.get("LOOM_OPUS_MODEL", DEFAULT_MODEL),
            max_tokens=max_tokens,
        )

    def send(
        self,
        user_content: str,
        cacheable: bool = False,
        max_tokens: int | None = None,
    ) -> str:
        """Append a user turn, call Opus, store + return the reply text.

        If ``cacheable`` is True, the user message is marked with
        ``cache_control={"type": "ephemeral"}`` so subsequent calls reuse
        it at ~10 % input cost. The system prompt is always cached.
        """
        client = _load_client()

        if cacheable:
            user_msg = {
                "role": "user",
                "content": [{
                    "type": "text",
                    "text": user_content,
                    "cache_control": {"type": "ephemeral"},
                }],
            }
        else:
            user_msg = {"role": "user", "content": user_content}
        self.messages.append(user_msg)

        # System prompt as a cached block so multi-turn calls amortize it.
        system_blocks = [{
            "type": "text",
            "text": self.system_prompt,
            "cache_control": {"type": "ephemeral"},
        }]

        t0 = time.time()
        resp = client.messages.create(
            model=self.model,
            max_tokens=max_tokens or self.max_tokens,
            system=system_blocks,
            messages=self.messages,
        )
        elapsed_ms = int((time.time() - t0) * 1000)

        text = _content_to_text(resp.content)
        # Persist Opus's reply as the next assistant turn so the session
        # can be resumed later and Opus sees its own prior output.
        self.messages.append({"role": "assistant", "content": text})

        usage = getattr(resp, "usage", None)
        cost = _estimate_cost(usage) if usage else 0.0
        self.total_cost_usd += cost
        self.turns.append(OpusTurnRecord(
            role="user→assistant",
            content_chars=len(text),
            duration_ms=elapsed_ms,
            input_tokens=getattr(usage, "input_tokens", 0) if usage else 0,
            output_tokens=getattr(usage, "output_tokens", 0) if usage else 0,
            cache_read_tokens=getattr(
                usage, "cache_read_input_tokens", 0) if usage else 0,
            cache_creation_tokens=getattr(
                usage, "cache_creation_input_tokens", 0) if usage else 0,
            cost_usd=cost,
        ))
        return text

    def save(self, path: Path | str) -> None:
        """Serialize the session to JSON for cross-process pickup."""
        from dataclasses import asdict
        data = {
            "system_prompt": self.system_prompt,
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": self.messages,
            "turns": [asdict(t) for t in self.turns],
            "total_cost_usd": self.total_cost_usd,
        }
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | str) -> "OpusSession":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            system_prompt=data["system_prompt"],
            model=data.get("model", DEFAULT_MODEL),
            max_tokens=data.get("max_tokens", DEFAULT_MAX_TOKENS),
            messages=data.get("messages", []),
            turns=[OpusTurnRecord(**t) for t in data.get("turns", [])],
            total_cost_usd=data.get("total_cost_usd", 0.0),
        )
