"""The log explains what the app did without repeating what the user typed."""
import logging
from types import SimpleNamespace

import pytest

SECRET = "zebra4417"


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.DEBUG)
    yield caplog
    lines = [r.getMessage() for r in caplog.get_records("call")]
    assert lines, "nothing was logged, so this test proves nothing"
    assert not [line for line in lines if SECRET in line]


@pytest.mark.parametrize("intent,confidence", [("NEUTRAL", 0.9), ("OPEN_CMD", 0.05), ("OPEN_CMD", 0.2)])
def test_unrecognised_text(log, intent, confidence):
    from shellsense.ui.interface import ShellSenseUI
    shown = []
    window = SimpleNamespace(_predict_request_id=1,
                             show_result_message=lambda text, **kw: shown.append(kw["show_actions"]))
    ShellSenseUI._on_brain_prediction_ready(window, 1, f"my pin is {SECRET}", intent, confidence)
    assert intent in log.text and "4-word" in log.text  # still useful for debugging
    assert shown == [True]  # the Feedback button is there to report the phrase by choice


def test_failed_prediction(log):
    from shellsense.ui.interface import BrainPredictWorker

    def fail(text):
        raise RuntimeError("model broke")
    BrainPredictWorker(SimpleNamespace(predict=fail), SECRET, 1).run()
    assert "model broke" in log.text


def test_failed_translation(log):
    from shellsense.services.conversion_parser import evaluate_translation
    evaluate_translation(f"translate {SECRET} to french", execute=True)


def test_record_without_a_name(log, tmp_path):
    from shellsense.core.db import DatabaseManager
    assert not DatabaseManager.save_entry(SimpleNamespace(), "password", "", SECRET)
