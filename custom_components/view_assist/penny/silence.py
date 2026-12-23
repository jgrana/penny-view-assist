"""Penny: say nothing when what she heard wasn't meant for her.

The microphone hears phone calls, side talk and other assistants, after a false "Hey Penny" or while she is still
listening for an answer. Claude is told to reply with TOKEN then. The agent (conversation.py) turns that into an empty
reply: nothing is spoken, no bubble, and she stops listening. The log keeps it as it is, so the weekly review can see
when she was silent and shouldn't have been.
"""

from __future__ import annotations

import re

TOKEN = "(silence)"

PROMPT = (
    "You hear this through a microphone in a busy home, so some of it isn't meant for you: one side of a phone call, "
    "people talking to each other, a TV, words for another assistant (\"Hey Google\"), or a scrap with no request in it "
    f"(\"Right. Yeah.\"). When it clearly wasn't said to you, reply with exactly {TOKEN} and nothing else, and use no tool. "
    "Nothing is said aloud then and you stop listening. When in doubt, it was for you: answer. It is always for you "
    "when it asks for something you can do or answer, names you, greets or thanks you, says something about you or "
    "about what you just did, or can be an answer to a question you just asked, however short (\"No.\", \"Can't.\", "
    "\"The second one.\"). Never write that word for any other reason."
)

_TOKEN = re.compile(r"^\W*silence\W*$", re.I)


def is_silence(text: str | None) -> bool:
    """Is this reply the token? Also when it is dressed up a little, or something was added behind it."""
    text = (text or "").strip()
    return bool(_TOKEN.match(text)) or text.lower().startswith(TOKEN)
