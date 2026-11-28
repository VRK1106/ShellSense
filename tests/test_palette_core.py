"""Core palette contract tests. Run: python -m pytest tests -q (from repo root)."""
import os
import sys
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellsense.services import math_parser, system_tuner  # noqa: E402
from shellsense.services.math_parser import evaluate_math  # noqa: E402


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """Any real action or network call during preview is a test failure."""
    def boom(*a, **k):
        raise AssertionError("side effect during preview")
    monkeypatch.setattr(system_tuner, "clean_temp_files", boom)
    monkeypatch.setattr(system_tuner, "disable_startup_app", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)


@pytest.mark.parametrize("q,expect", [
    ("15% of 80", "12"),
    ("sqrt(144)", "12"),
    ("2+2", "4"),
])
def test_basic_math(q, expect):
    ok, res = evaluate_math(q)
    assert ok and expect in str(res)


@pytest.mark.parametrize("q", ["9**9**9**9", "10^1000000", "99999999999**99999999999"])
def test_huge_pow_does_not_hang(q):
    ok, res = evaluate_math(q)  # must return fast, never raise
    assert isinstance(res, (str, type(None)))


@pytest.mark.parametrize("q", ["sqrt(-1)", "1/0", "log(0)"])
def test_math_domain_errors_are_reported(q):
    ok, res = evaluate_math(q)
    assert ok is True and "error" in str(res).lower()


@pytest.mark.parametrize("q", [
    "pc is slow", "clean temp files", "slow pc",
    "disable chrome from startup",
])
def test_tuner_phrases_are_preview_only(q):
    # fixture makes clean_temp_files/disable_startup_app raise if called
    ok, res = evaluate_math(q)  # execute defaults to False
    assert ok and "Press Enter" in res


@pytest.mark.parametrize("q", ["timer 5 minutes", "timer 99999 hours", "set timer 0 seconds"])
def test_timer_preview_creates_nothing(q, tmp_path, monkeypatch):
    from shellsense.services import timer_service
    for name in ("TIMERS_PATH",):
        if hasattr(timer_service, name):
            monkeypatch.setattr(timer_service, name, str(tmp_path / "t.json"))
    evaluate_math(q)
    assert not (tmp_path / "t.json").exists()


def test_timer_clamp():
    from shellsense.services import timer_service
    assert timer_service.clamp_duration_ms(10**15) <= 86_400_000
    assert timer_service.clamp_duration_ms(0) >= 1000


@pytest.mark.parametrize("q", ["translate hello to spanish", "hello in french"])
def test_translation_preview_never_touches_network(q):
    evaluate_math(q)  # urlopen is patched to raise


@pytest.mark.parametrize("q", ["dec 5 to base 1", "dec 5 to base 0", "dec 5 to base 99"])
def test_bad_bases_return_fast(q):
    ok, res = evaluate_math(q)
    assert isinstance(res, (str, type(None)))


def test_base_conversion_ok():
    ok, res = evaluate_math("dec 255 to hex")
    assert ok and "ff" in str(res).lower()


def test_tiny_unit_not_zero():
    ok, res = evaluate_math("1 mm to km")
    assert ok and not str(res).strip().startswith("0.0000 ") and "0.0000 km" not in str(res)


def test_atomic_write_survives_bad_json(tmp_path):
    from shellsense.core.config_manager import ConfigManager
    p = tmp_path / "x.json"
    p.write_text("{not json", encoding="utf-8")
    data = ConfigManager.read_data(str(p), "test_collection") if hasattr(ConfigManager, "read_data") else {}
    assert isinstance(data, dict)


def test_vault_roundtrip_and_empty_password():
    from shellsense.services.vault_service import VaultService
    enc = VaultService.encrypt_value("s3cret ", "pw")
    assert enc.startswith("ENC:") and VaultService.decrypt_value(enc, "pw") == "s3cret "
    with pytest.raises(ValueError):
        VaultService.encrypt_value("x", "")


def test_no_heavy_imports_at_startup():
    import subprocess
    code = ("import sys; sys.path.insert(0,'src'); import shellsense.services.math_parser;"
            "print([m for m in ('sklearn','pandas','uvicorn','fastapi','firebase_admin') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=os.path.join(os.path.dirname(__file__), "..")).stdout.strip()
    assert out == "[]", out


@pytest.mark.parametrize("raw,expect_first", [
    ("del /q/f/s %TEMP%\*", ["cmd", "/c"]),
    ("taskkill /f /im explorer.exe & start explorer.exe", ["cmd", "/c"]),
    ('"C:\Program Files\App\a.exe" --x', None),
    (["ipconfig", "/flushdns"], None),
    ("", []),
])
def test_executor_normalize(raw, expect_first):
    from shellsense.services.executor import CommandExecutor
    out = CommandExecutor._normalize_command(raw)
    if expect_first is None:
        assert out and out[0].lower() not in ("cmd", "cmd.exe")
    elif expect_first == []:
        assert out == []
    else:
        assert out[:2] == expect_first


def test_executor_unbalanced_quote_fails_safe():
    from shellsense.services.executor import CommandExecutor
    try:
        out = CommandExecutor._normalize_command('echo "oops')
        assert isinstance(out, list)
    except ValueError:
        pass  # execute() catches ValueError and returns False


def test_ml_candidates_nonempty():
    from shellsense.services.local_model_service import LocalModelService
    res = LocalModelService().get_ranked_intent_candidates("show my ip address")
    assert res, "ranked ML candidates empty - lazy brain load regression"


def test_snippet_word_matching(monkeypatch):
    from shellsense.services import math_parser as mp
    monkeypatch.setattr(mp, "load_snippets", lambda: {
        "College_address": "1 Main St", "Home_wifi_password": "hunter2", "lock": "x"})
    # natural phrases must NOT be hijacked by single shared words
    assert mp.evaluate_snippets("show my ip address") == (False, None)
    assert mp.evaluate_snippets("lock the computer screen") == (False, None)
    # whole-word and while-typing prefix matches still work
    assert mp.evaluate_snippets("college address") == (True, "Copied: 1 Main St")
    assert mp.evaluate_snippets("copy my college add")[0] is True
    ok, res = mp.evaluate_snippets("wifi password")
    assert ok and "hunter2" in res


def test_cloud_sync_is_off_by_default():
    import sys
    from shellsense.core import config_manager as cm
    assert cm.CLOUD_SYNC_ENABLED is False and cm._get_firestore_db() is None
    cm.ConfigManager.get_snippets()
    assert "firebase_admin" not in sys.modules
