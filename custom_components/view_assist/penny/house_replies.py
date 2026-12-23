"""Penny: Claude shouldn't take back what the house really did.

Some requests are answered without Claude: the wall's quick commands (lists, timers, cameras), Home Assistant's
own sentences, and "learn my voice". Home Assistant keeps them in the same conversation, so on the next request
Claude finds replies it seems to have given ("Added milk", "I know your voice now") with no action of its own
behind them, or with a tool it doesn't have. It then apologizes for things that were right.

So before a request goes to Claude, those exchanges are taken out of its history and it is told about them
instead: what was asked, what the house answered, and that it really happened. Only Claude's copy of the
conversation changes; penny/conversation_log.py has already written every line.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback

from ..const import DOMAIN

DATA = f"{DOMAIN}_penny_house_replies"
KEEP = 12
CLIP = 300
NO_ANSWER = "(no response)"

INTRO = (
    "Earlier in this conversation the house answered these requests itself, before they reached you (newest last). "
    "Each reply says what really happened, so treat it as true. Not seeing a tool call for it is normal: never correct "
    "it, apologize for it or say you can't do it. Bring one up only if the person does."
)


def _find_log(hass: HomeAssistant, conversation_id: str | None) -> Any | None:
    from homeassistant.components.conversation import chat_log as ha  # noqa: PLC0415

    if (log := ha.current_chat_log.get()) and log.conversation_id == conversation_id:
        return log
    return (hass.data.get(ha.DATA_CHAT_LOGS) or {}).get(conversation_id)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= CLIP else f"{text[:CLIP]}…"


def split(content: list[Any], agent: str) -> tuple[list[Any], list[tuple[str, str]]]:
    """(history without the house's exchanges, those exchanges as (asked, answered)). The last request stays."""
    asked = [i for i, c in enumerate(content) if c.role == "user"]
    if len(asked) < 2:
        return content, []
    keep, house = list(content[: asked[0]]), []
    for start, end in zip(asked, asked[1:], strict=False):
        turn = content[start:end]
        replies = [c for c in turn if c.role == "assistant"]
        said = " ".join(c.content.strip() for c in replies if c.content and c.content.strip())
        if replies and said and said != NO_ANSWER and all(c.agent_id != agent for c in replies):
            house.append((turn[0].content, said))
        else:
            keep += turn
    return keep + content[asked[-1] :], house


def without_thinking(content: list[Any]) -> list[Any]:
    """The same history, without Claude's saved thinking.

    Anthropic ties a thinking block to the system prompt it was written under, and Penny's changes between requests
    (who is speaking, what the house did, what she remembers). Sent back later, the whole request is refused with
    "Invalid signature in thinking block". What Claude said and did stays.
    """
    kept = []
    for c in content:
        if c.role == "assistant":
            native = getattr(c, "native", None)
            for name in ("thinking_signature", "redacted_thinking"):
                if getattr(native, name, None) is not None:
                    setattr(native, name, None)
            # A reply that was only thinking would leave an empty message, which is refused too.
            if not (c.content and c.content.strip()) and not c.tool_calls:
                continue
        kept.append(c)
    return kept


@callback
def forget_thinking(hass: HomeAssistant, conversation_id: str | None) -> None:
    """Before a new request: drop the thinking of the earlier ones in this conversation."""
    if not conversation_id or not (log := _find_log(hass, conversation_id)):
        return
    history = without_thinking(log.content)
    if len(history) != len(log.content):
        if isinstance(getattr(log, "turn_start", None), int):
            log.turn_start = max(0, log.turn_start - (len(log.content) - len(history)))
        log.content[:] = history


@callback
def prompt_for(hass: HomeAssistant, conversation_id: str | None, agent: str, sample_text: str) -> str | None:
    """Take the house's exchanges out of Claude's history; returns what to tell it about them."""
    if not conversation_id or not (log := _find_log(hass, conversation_id)):
        return None
    known: dict[str, list[tuple[str, str]]] = hass.data.setdefault(DATA, {})
    from homeassistant.components.conversation import chat_log as ha  # noqa: PLC0415

    for old in known.keys() - (hass.data.get(ha.DATA_CHAT_LOGS) or {}).keys() - {conversation_id}:
        del known[old]

    history, new = split(log.content, agent)
    if new:
        # The start of this turn, for Home Assistant's own trace, moves up by what was taken out.
        if isinstance(getattr(log, "turn_start", None), int):
            log.turn_start = max(0, log.turn_start - (len(log.content) - len(history)))
        log.content[:] = history
        lines = known.setdefault(conversation_id, [])
        for asked, said in new:
            # A voice lesson is many replies in a row: the last one says how it ended.
            if asked == sample_text and lines and lines[-1][0] == asked:
                lines.pop()
            lines.append((asked, said))
        del lines[:-KEEP]
    if not (lines := known.get(conversation_id)):
        return None
    told = (("(a voice lesson)" if asked == sample_text else f'Asked: "{_clip(asked)}"') + f' House: "{_clip(said)}"' for asked, said in lines)
    return "\n".join([INTRO, *(f"- {t}" for t in told)])
