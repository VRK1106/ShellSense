"""The user's own records: no starter data, plain snippets, and saving from the bar."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog

from shellsense.core.config_manager import ConfigManager
from shellsense.services import records
from shellsense.services.file_shortcuts_parser import load_file_shortcuts
from shellsense.services.math_parser import evaluate_math, load_snippets
from shellsense.services.vault_service import VaultService


@pytest.fixture(scope="module")
def qt():
    yield QApplication.instance() or QApplication([])


def snippet_dialog(name="", value="", **kwargs):
    from shellsense.ui.dialogs import SnippetItemEditDialog
    return SnippetItemEditDialog(name, value, **kwargs)


def test_a_new_install_has_no_sample_records(tmp_path):
    assert load_snippets() == load_file_shortcuts() == {}
    assert ConfigManager.get_shortcuts() == ConfigManager.get_commands() == {}
    assert not list(tmp_path.glob("*_path.json"))


def test_saved_snippet_can_be_copied_and_deleted(qt):
    assert records.save_record(records.SNIPPET, "home_address", "12 Lake Road\nChennai")
    assert evaluate_math("copy home address") == (True, "Copied: 12 Lake Road\nChennai")
    assert records.save_record(records.SNIPPET, "Home", "x", replaces=("home_address",))
    assert load_snippets() == {"Home": "x"}


def test_snippets_and_passwords_show_in_their_own_tabs(qt):
    from shellsense.ui.widgets import ViewerTabWidget
    widget = ViewerTabWidget()
    records.save_record(records.SNIPPET, "email", "me@example.com")
    records.save_record(records.PASSWORD, "wifi", VaultService.encrypt_value("s3cret", "pw"))
    widget.refresh_all()
    names = [widget.tab_widget.tabText(i) for i in range(4)]
    assert names == ["Snippets", "Files", "Commands", "Passwords"]
    assert widget.snippets_table.rowCount() == widget.vault_table.rowCount() == 1
    assert widget.snippets_table.item(0, 1).text() == "me@example.com"
    assert widget.vault_table.item(0, 0).text() == "wifi"

    for index, table in enumerate(widget._tables()):
        widget.tab_widget.setCurrentIndex(index)
        assert widget.tab_widget.currentWidget() is table
        assert widget._NOUNS[index] in widget.search_filter.placeholderText()
        assert not widget.add_btn.isHidden()
    widget.tab_widget.setCurrentWidget(widget.settings_tab)
    assert widget.add_btn.isHidden()

    widget.tab_widget.setCurrentIndex(0)
    widget._on_snippet_double_clicked(widget.snippets_table.item(0, 0))
    assert QApplication.clipboard().text() == "me@example.com"


@pytest.mark.parametrize("kind", [records.FILE, records.COMMAND, records.SNIPPET])
def test_empty_name_or_value_is_not_saved(qt, kind):
    assert not records.save_record(kind, " ", "x") and not records.save_record(kind, "x", " ")


def test_replacing_a_snippet_takes_a_second_press(qt):
    records.save_record(records.SNIPPET, "email", "old@example.com")
    dialog = snippet_dialog("Email", "new@example.com")
    dialog.save_btn.click()
    assert "already exists" in dialog.error_lbl.text() and dialog.save_btn.text() == "Replace"
    assert load_snippets() == {"email": "old@example.com"}
    dialog.name_input.setText("email2")
    assert dialog.save_btn.text() == "Save"  # a new name needs a new warning
    dialog.name_input.setText("Email")
    dialog.save_btn.click()
    assert load_snippets() == {"email": "old@example.com"}
    dialog.save_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert load_snippets() == {"Email": "new@example.com"}


def test_a_snippet_never_replaces_a_password(qt):
    secret = VaultService.encrypt_value("s3cret", "pw")
    records.save_record(records.PASSWORD, "bank", secret)
    dialog = snippet_dialog("Bank", "x")
    dialog.save_btn.click()
    dialog.save_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted and load_snippets() == {"bank": secret}


def test_secret_looking_and_taken_name_needs_both_warnings(qt):
    records.save_record(records.SNIPPET, "area pin", "1")
    dialog = snippet_dialog("Area PIN", "600001")
    dialog.save_btn.click()
    assert "not encrypted" in dialog.error_lbl.text()
    dialog.save_btn.click()
    assert "already exists" in dialog.error_lbl.text()
    dialog.save_btn.click()
    assert load_snippets() == {"Area PIN": "600001"}


def test_renaming_keeps_one_record(qt):
    records.save_record(records.SNIPPET, "mail", "me@example.com")
    dialog = snippet_dialog("mail", "me@example.com", is_edit=True)
    dialog.name_input.setText("email")
    dialog.save()
    assert load_snippets() == {"email": "me@example.com"}


def test_failed_save_keeps_the_old_record_and_the_dialog(qt, monkeypatch):
    from shellsense.core.db import DatabaseManager
    records.save_record(records.SNIPPET, "mail", "me@example.com")
    monkeypatch.setattr(DatabaseManager, "save_entry", lambda *a, **k: False)
    dialog = snippet_dialog("mail", "me@example.com", is_edit=True)
    dialog.name_input.setText("email")
    dialog.save()
    assert dialog.result() != QDialog.DialogCode.Accepted and load_snippets() == {"mail": "me@example.com"}


def test_enter_saves_a_filled_snippet(qt):
    dialog = snippet_dialog("email", "me@example.com")
    dialog.show()
    QTest.keyClick(dialog.focusWidget(), Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted and load_snippets() == {"email": "me@example.com"}


def test_overlong_text_is_refused(qt):
    dialog = snippet_dialog("log", "x" * (records.MAX_SNIPPET_CHARS + 1))
    dialog.save()
    assert "too long" in dialog.error_lbl.text() and load_snippets() == {}


def test_file_dialog_enter_picks_the_file_then_saves(qt, monkeypatch, tmp_path):
    from shellsense.ui import dialogs
    monkeypatch.setattr(dialogs.QFileDialog, "getOpenFileName", lambda *a, **k: (str(tmp_path / "cv.pdf"), ""))
    dialog = dialogs.ShortcutItemEditDialog()
    dialog.show()
    dialog.name_input.setText("resume")
    QTest.keyClick(dialog.name_input, Qt.Key.Key_Return)
    assert load_file_shortcuts() == {"resume": str(tmp_path / "cv.pdf")}


# --- Phrases ---

@pytest.mark.parametrize("text, kind, name, value", [
    ("add", "", "", ""),
    ("Save", "", "", ""),
    ("add file", records.FILE, "", ""),
    ("add shortcut", records.FILE, "", ""),
    ("add a file called resume", records.FILE, "resume", ""),
    ("save file resume = C:\\cv.pdf", records.FILE, "resume", "C:\\cv.pdf"),
    ("add a command", records.COMMAND, "", ""),
    ("add command deploy = git push origin a=b", records.COMMAND, "deploy", "git push origin a=b"),
    ("add password", records.PASSWORD, "", ""),
    ("save password = hunter2", records.PASSWORD, "", "hunter2"),
    ("add snippet", records.SNIPPET, "", ""),
    ("store a value", records.SNIPPET, "", ""),
    ("add snippet email", records.SNIPPET, "email", ""),
    ("save email = me@example.com", records.SNIPPET, "email", "me@example.com"),
    ("save my Home Address = 12 Lake Road", records.SNIPPET, "Home Address", "12 Lake Road"),
    ("save wifi password = a=b c", records.PASSWORD, "wifi password", "a=b c"),
    ("save github_token = ghp_x", records.PASSWORD, "github_token", "ghp_x"),
    ("store my api key = x", records.PASSWORD, "api key", "x"),
    ("save wifi password: hunter2", records.PASSWORD, "wifi password", "hunter2"),
    ("save my wifi password", records.PASSWORD, "wifi password", ""),
    ("save zoom link: https://zoom.us/j/1?a=b", records.SNIPPET, "zoom link", "https://zoom.us/j/1?a=b"),
])
def test_phrases_that_save(text, kind, name, value):
    assert records.parse_save_request(text) == records.SaveRequest(kind, name, value)


@pytest.mark.parametrize("text, name", [
    ("save this", ""), ("Save it now", ""), ("store copied text", ""), ("save this as order number", "order number")])
def test_save_this_uses_the_clipboard(text, name):
    assert records.parse_save_request(text) == records.SaveRequest(records.SNIPPET, name, "", from_clipboard=True)


@pytest.mark.parametrize("text", [
    "", "add 5 and 3", "add 5 and 3 =", "add 5 and 3 = 8", "add 10% to 500", "add 10 % to 500 = 550",
    "add 5", "5 + 3", "save battery", "address", "saved", "add text to image", "storage", "copy email",
    "open file resume", "save C:\\notes.txt", "timer 5 min save file", "save energy tips"])
def test_phrases_that_do_not_save(text):
    assert records.parse_save_request(text) is None


def test_sums_still_work():
    assert evaluate_math("add 5 and 3") == (True, "8")
    assert evaluate_math("add 10% to 500") == (True, "550")
