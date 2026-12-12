"""Typo suggestions for the first word of an unrecognised palette query."""
import difflib

# Leading words the palette understands. Keep in sync with the README command table.
COMMAND_WORDS = (
    "timer", "alarm", "translate", "open", "launch", "copy", "today", "days",
    "length", "weight", "speed", "volume", "temperature", "pressure", "currency",
    "timezone", "calculate", "convert",
)


def suggest_command(text: str) -> str | None:
    """Return `text` with a misspelled first word corrected, or None if nothing is close."""
    parts = text.strip().split(None, 1)
    if not parts:
        return None
    word = parts[0].lower()
    if word in COMMAND_WORDS:
        return None
    close = difflib.get_close_matches(word, COMMAND_WORDS, n=1, cutoff=0.75)
    if not close:
        return None
    return " ".join([close[0], *parts[1:]])
