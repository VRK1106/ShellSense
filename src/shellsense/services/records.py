"""Saving the user's own records, and the bar phrases that start it ('add file', 'save email = ...').

Snippets and passwords share one store: a value encrypted by VaultService is a password,
anything else is a plain snippet. Phrases are matched by fixed rules, never by the ML model,
because a wrong guess could put private text in the wrong place.
"""
import re
from dataclasses import dataclass

from shellsense.core.db import DatabaseManager
from shellsense.services.vault_service import VaultService

SNIPPET, FILE, COMMAND, PASSWORD = "snippet", "file", "command", "password"
# The whole store is read on every keystroke, so one entry must stay small.
MAX_SNIPPET_CHARS = 20_000

_CATEGORY = {SNIPPET: "vault", PASSWORD: "vault", FILE: "file", COMMAND: "command"}


def _names(kind: str) -> dict:
    """{saved name: value} for the store that holds this kind."""
    db = DatabaseManager.get_instance()
    if kind == FILE:
        return {r["shortcut_name"]: r["file_path"] for r in db.get_file_shortcuts()}
    if kind == COMMAND:
        return {r["command_name"]: r["command_string"] for r in db.get_terminal_commands()}
    return {r["key_name"]: r["encrypted_value"] for r in db.get_vault_passwords()}


def _same(name: str) -> str:
    """Names that 'copy <name>' cannot tell apart are the same name."""
    return " ".join(name.lower().replace("_", " ").split())


def find_existing(kind: str, name: str, ignore: str = ""):
    """(saved name, is it a password) for a record this name would collide with, or None."""
    for saved, value in _names(kind).items():
        if saved != ignore and _same(saved) == _same(name):
            return saved, VaultService.is_encrypted(value)
    return None


def save_record(kind: str, name: str, value: str, replaces: tuple = ()) -> bool:
    """Save first, then drop the records it replaces, so a failed save loses nothing."""
    db = DatabaseManager.get_instance()
    category = _CATEGORY[kind]
    name = name.strip()
    if not db.save_entry(category, name, value):
        return False
    for old in replaces:
        if old and old != name:
            db.delete_entry(category, old)
    return True


# --- Phrases typed in the bar ---

@dataclass
class SaveRequest:
    kind: str = ""  # empty: ask which kind
    name: str = ""
    value: str = ""
    from_clipboard: bool = False


_KIND_WORDS = {
    FILE: r"file\s+shortcuts?|files?|folders?|shortcuts?",
    COMMAND: r"commands?",
    PASSWORD: r"passwords?|secrets?",
    SNIPPET: r"snippets?|texts?|notes?|values?",
}
_ARTICLE = r"(?:(?:a|an|the|my|new)\s+)*"
_CLIPBOARD = re.compile(
    r"(?:save|store|add)\s+(?:this|it|that|copied\s+text|what\s+i\s+copied)(?:\s+now)?(?:\s+as\s+(?P<name>.+))?", re.I)
_SET = r"\s*(?:=|:\s)\s*(?P<value>.+)"  # 'name = value' or 'name: value'
_KINDS = [(kind, re.compile(rf"(?:save|store|add)\s+{_ARTICLE}(?:{words})(?:\s+(?:called|named))?"
                            rf"(?:\s+(?P<name>[^=]+?))?(?:{_SET})?", re.I | re.S))
          for kind, words in _KIND_WORDS.items()]
_NAMED_PASSWORD = re.compile(rf"(?:save|store|add)\s+{_ARTICLE}(?P<name>[^=]+\spassword)", re.I)
_ASSIGN = re.compile(rf"(?:save|store|add)\s+{_ARTICLE}(?P<name>[^=]+?){_SET}", re.I | re.S)
_SECRET_NAME = re.compile(
    r"\b(?:password|passwd|pwd|passcode|passphrase|pin|secret|cvv|otp|token|credential|(?:api|private|secret)\s+key)s?\b", re.I)
_SUM = re.compile(r"[\d.,]+\s*(?:%|percent\b|and\b|to\b|plus\b|[-+*/]|$)", re.I)


def looks_secret(name: str) -> bool:
    return bool(_SECRET_NAME.search(name.replace("_", " ").replace("-", " ")))


def parse_save_request(text: str):
    """SaveRequest for a phrase that asks to save something, else None. 'add 5 and 3' stays a sum."""
    text = (text or "").strip()
    if text.lower() in ("add", "save", "store"):
        return SaveRequest()
    m = _CLIPBOARD.fullmatch(text)
    if m:
        return SaveRequest(SNIPPET, (m["name"] or "").strip(), from_clipboard=True)
    for kind, pattern in _KINDS:
        m = pattern.fullmatch(text)
        if m:
            name, value = (m["name"] or "").strip(), (m["value"] or "").strip()
            if not value and re.match(r"(?:to|in|into|from|on|and)\b", name, re.I):
                return None  # 'add text to image' is about something else
            return SaveRequest(kind, name, value)
    m = _NAMED_PASSWORD.fullmatch(text)
    if m:
        return SaveRequest(PASSWORD, m["name"].strip())
    m = _ASSIGN.fullmatch(text)
    if m and not _SUM.match(m["name"]):
        name = m["name"].strip()
        return SaveRequest(PASSWORD if looks_secret(name) else SNIPPET, name, m["value"].strip())
    return None
