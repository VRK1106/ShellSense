"""The bar itself, driven by the keyboard: help, saving, the copied-text button and the welcome window."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog

from shellsense.core import clipboard, config
from shellsense.services import records
from shellsense.services.math_parser import HELP_EXAMPLES, evaluate_math, load_snippets
from shellsense.ui import interface
from shellsense.ui.dialogs import WelcomeDialog


@pytest.fixture
def copied(monkeypatch):
    """Whether Windows says there is copied text. Reading it still goes through Qt."""
    state = {"text": False, "count": 1}
    monkeypatch.setattr(clipboard, "holds_text", lambda: state["text"])
    monkeypatch.setattr(clipboard, "change_count", lambda: state["count"])
    return state


@pytest.fixture
def bar(tmp_path, monkeypatch, copied):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "TIMERS_PATH", str(tmp_path / "timers.json"))
    monkeypatch.setattr(interface.ShellSenseUI, "refresh_hotkey", lambda self, force=False: None)
    monkeypatch.setattr(interface.BrainPredictWorker, "start", lambda self: pytest.fail("reached the ML model"))
    window = interface.ShellSenseUI()
    window.show_bar()
    app.processEvents()
    yield window
    app.removeEventFilter(window)
    window.hide()
    window.tray_icon.hide()
    window.deleteLater()
    app.processEvents()


def press(bar, key):
    QTest.keyClick(bar.search_bar.input_field, key)


def enter(bar, text):
    bar.search_bar.setText(text)
    press(bar, Qt.Key.Key_Return)


@pytest.fixture
def dialogs(monkeypatch):
    """Stands in for the user: records what each save dialog showed, then presses its save method."""
    shown = []
    answer = {"code": QDialog.DialogCode.Accepted}

    def fake(kind, name_field):
        def run(self):
            shown.append((kind, getattr(self, name_field).text(), self))
            if answer["code"] == QDialog.DialogCode.Accepted:
                self.save()
            return answer["code"]
        return run
    monkeypatch.setattr(interface.SnippetItemEditDialog, "exec", fake("snippet", "name_input"))
    monkeypatch.setattr(interface.ShortcutItemEditDialog, "exec", fake("file", "name_input"))
    monkeypatch.setattr(interface.CommandItemEditDialog, "exec", fake("command", "name_input"))
    monkeypatch.setattr(interface.VaultItemEditDialog, "exec", fake("password", "key_input"))
    shown_and_answer = type("Dialogs", (), {"shown": shown, "answer": answer})
    return shown_and_answer


def answer_text(bar):
    return bar.result_label.text()


# --- Help ---

def test_tab_takes_the_example_and_question_mark_opens_help(bar):
    assert "?: all features" in bar.hint_label.text() and "Tab: try example" in bar.hint_label.text()
    example = bar.search_bar.placeholderText()
    press(bar, Qt.Key.Key_Tab)
    assert bar.search_bar.text() == example
    bar.search_bar.clear()
    QTest.keyClicks(bar.search_bar.input_field, "?")
    assert Qt.mightBeRichText(answer_text(bar))
    assert "fill:0" in answer_text(bar) and bar.result_label.isVisible() and bar.search_bar.text() == ""


def test_keys_stay_plain_while_typing_a_secret(bar):
    enter(bar, "/vault")
    enter(bar, "github")
    press(bar, Qt.Key.Key_Tab)
    QTest.keyClicks(bar.search_bar.input_field, "?1")
    assert bar.search_bar.text().endswith("?1") and bar.result_label.isHidden()


def test_number_picks_one_of_several_matches(bar):
    records.save_record(records.SNIPPET, "work email", "w@example.com")
    records.save_record(records.SNIPPET, "home email", "h@example.com")
    enter(bar, "copy email")
    first = bar._choices[0]
    press(bar, Qt.Key.Key_1)
    assert QApplication.clipboard().text() == load_snippets()[first]


def test_question_mark_inside_a_query_is_just_text(bar):
    QTest.keyClicks(bar.search_bar.input_field, "5+3?")
    assert bar.search_bar.text() == "5+3?"


@pytest.mark.parametrize("word", ["help", "?"])
def test_help_example_fills_the_bar_and_runs_nothing(bar, word, monkeypatch):
    enter(bar, word)
    monkeypatch.setattr(bar, "process_command", lambda: pytest.fail("a click must not run anything"))
    for index, example in enumerate(HELP_EXAMPLES):
        bar.result_label.linkActivated.emit(f"fill:{index}")
        assert bar.search_bar.text() == example
    assert bar.result_label.isHidden()


@pytest.mark.parametrize("example", [*HELP_EXAMPLES, *(e for e, _ in WelcomeDialog.EXAMPLES)])
def test_every_advertised_example_does_something(example):
    from shellsense.services.brain_service import get_brain
    if example in ("settings", "copy email") or records.parse_save_request(example):
        return  # handled by the bar itself; covered below
    if example.startswith(("lock screen", "shutdown in")):
        assert get_brain().predict(example)[0] in ("LOCK_SCREEN", "SHUTDOWN_TIMER", "POWER_OFF_TIMER")
        return
    handled, result = evaluate_math(example, execute=False)
    assert handled and "rror" not in result


# --- Saving from the bar ---

def test_save_with_a_value_shows_it_then_saves(bar, dialogs):
    enter(bar, "save email = me@example.com")
    assert dialogs.shown[0][:2] == ("snippet", "email")
    assert load_snippets() == {"email": "me@example.com"}
    assert "copy email" in answer_text(bar)
    enter(bar, "copy email")
    assert QApplication.clipboard().text() == "me@example.com"


def test_a_password_goes_to_the_encrypted_form_and_leaves_no_trace(bar, dialogs):
    dialogs.answer["code"] = QDialog.DialogCode.Rejected
    enter(bar, "save wifi password = hunter2")
    kind, name, dialog = dialogs.shown[0]
    assert (kind, name, dialog.val_input.text()) == ("password", "wifi password", "hunter2")
    assert dialog.val_input.echoMode() == dialog.val_input.EchoMode.Password
    assert load_snippets() == {}
    bar.feedback_share_checkbox.setChecked(True)
    bar.selected_rating = 3
    traces = [*bar.query_history.recent(9), bar.last_query, bar.last_output, bar.hint_label.text(),
              bar.search_bar.text(), answer_text(bar), *bar._feedback_payload("").values()]
    assert not any("hunter2" in t for t in traces)


@pytest.mark.parametrize("text, kind", [("add file", "file"), ("add a command", "command"), ("add password", "password"),
                                        ("store a value", "snippet")])
def test_trigger_words_open_the_right_form(bar, dialogs, text, kind):
    dialogs.answer["code"] = QDialog.DialogCode.Rejected
    enter(bar, text)
    assert dialogs.shown[0][:2] == (kind, "")
    assert bar.result_label.isHidden() and bar.isVisible()


@pytest.mark.parametrize("number, kind", [(1, "snippet"), (2, "file"), (3, "command"), (4, "password")])
def test_add_alone_offers_four_choices(bar, dialogs, number, kind):
    dialogs.answer["code"] = QDialog.DialogCode.Rejected
    enter(bar, "add")
    assert not dialogs.shown
    QTest.keyClicks(bar.search_bar.input_field, str(number))
    assert dialogs.shown[0][0] == kind


def test_closed_choices_do_not_swallow_digits(bar, dialogs):
    enter(bar, "add")
    QTest.keyClicks(bar.search_bar.input_field, "x")
    bar.search_bar.clear()
    QTest.keyClicks(bar.search_bar.input_field, "2")
    assert not dialogs.shown and bar.search_bar.text() == "2"


def test_missing_snippet_offers_to_add_it(bar, dialogs):
    dialogs.answer["code"] = QDialog.DialogCode.Rejected
    enter(bar, "copy my <b>email")
    assert "No snippet called" in answer_text(bar) and "&lt;b&gt;email" in answer_text(bar)
    bar.result_label.linkActivated.emit("choice:0")
    assert dialogs.shown[0][:2] == ("snippet", "<b>email")
    enter(bar, "copy github password")
    QTest.keyClicks(bar.search_bar.input_field, "1")
    assert dialogs.shown[1][:2] == ("password", "github password")
    enter(bar, "copy file resume")
    QTest.keyClicks(bar.search_bar.input_field, "1")
    assert dialogs.shown[2][:2] == ("file", "resume")


def test_sums_are_not_taken_for_saving(bar, dialogs):
    enter(bar, "add 5 and 3")
    assert not dialogs.shown and "8" in answer_text(bar)


def test_a_snippet_with_markup_is_shown_as_text(bar):
    records.save_record(records.SNIPPET, "tag", "<b>hi</b>\nthere")
    enter(bar, "copy tag")
    assert QApplication.clipboard().text() == "<b>hi</b>\nthere" and "&lt;b&gt;" in answer_text(bar)


def test_preview_never_shows_encrypted_text(bar):
    from shellsense.services.vault_service import VaultService
    records.save_record(records.PASSWORD, "github", VaultService.encrypt_value("x", "pw"))
    bar.search_bar.setText("copy github")
    bar._update_live_preview()
    assert "unlock github" in answer_text(bar) and "ENC:" not in answer_text(bar)


# --- Copied text ---

@pytest.fixture
def from_another_app(monkeypatch, copied):
    copied["text"] = True
    monkeypatch.setattr(type(QApplication.clipboard()), "ownsClipboard", lambda self: False, raising=False)
    return copied


def reopen(bar):
    bar.hide_and_clear()
    bar.show_bar()


def test_copied_text_button(bar, dialogs, from_another_app):
    QApplication.clipboard().setText("ORD-1234")
    reopen(bar)
    assert bar.copied_btn.isVisible() and bar.size().height() == interface.BASE_SIZE[1]
    bar.search_bar.setText("5")
    assert not bar.copied_btn.isVisible()
    bar.search_bar.clear()
    assert bar.copied_btn.isVisible()

    dialogs.answer["code"] = QDialog.DialogCode.Rejected
    bar.copied_btn.click()
    assert dialogs.shown[0][2].value_input.toPlainText() == "ORD-1234"
    assert bar.copied_btn.isVisible()  # cancelled, so still on offer

    dialogs.answer["code"] = QDialog.DialogCode.Accepted
    enter(bar, "save this as order number")
    assert load_snippets() == {"order number": "ORD-1234"}
    reopen(bar)
    assert not bar.copied_btn.isVisible()  # already saved
    from_another_app["count"] += 1
    reopen(bar)
    assert bar.copied_btn.isVisible()


def test_no_button_without_text_or_for_our_own_answer(bar, copied, monkeypatch):
    assert not bar.copied_btn.isVisible()
    copied["text"] = True
    monkeypatch.setattr(type(QApplication.clipboard()), "ownsClipboard", lambda self: True, raising=False)
    reopen(bar)
    assert not bar.copied_btn.isVisible()


def test_opening_the_bar_does_not_read_the_clipboard(bar, from_another_app, monkeypatch):
    monkeypatch.setattr(type(QApplication.clipboard()), "text", lambda *a: pytest.fail("read the clipboard"), raising=False)
    reopen(bar)
    assert bar.copied_btn.isVisible()


def test_save_this_with_nothing_copied(bar, dialogs):
    QApplication.clipboard().clear()
    enter(bar, "save this")
    assert not dialogs.shown and "no copied text" in answer_text(bar)


# --- Opening ---

def test_icon_keeps_what_was_typed_and_never_closes(bar):
    bar.search_bar.setText("15% of")
    bar.show_bar("Icon")
    assert bar.isVisible() and bar.search_bar.text() == "15% of"


def test_tray_double_click_leaves_the_bar_open(bar):
    from PyQt6.QtWidgets import QSystemTrayIcon
    for start_open in (True, False):
        bar.setVisible(start_open)
        bar.on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
        bar.on_tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        assert bar.isVisible()


@pytest.mark.parametrize("already_open", [True, False])
def test_try_it_now_types_the_first_example(bar, monkeypatch, already_open):
    from types import SimpleNamespace
    bar.native_hotkey = SimpleNamespace(name="Ctrl+Shift+Space", registered=True)
    if not already_open:
        bar.hide_and_clear()
    bar.show_welcome()
    bar._welcome.accept()
    assert bar.isVisible() and not bar._welcome.isVisible()
    assert bar.search_bar.text() == "18% gst on 2499"


def test_clicking_an_icon_closes_the_welcome_window(bar):
    from types import SimpleNamespace
    bar.native_hotkey = SimpleNamespace(name="Ctrl+Shift+Space", registered=True)
    bar.hide_and_clear()
    bar.show_welcome()
    bar.show_bar("Icon")
    assert bar.isVisible() and not bar._welcome.isVisible()
