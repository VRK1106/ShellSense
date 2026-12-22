"""Records screen: empty/no-match messages, row actions, local timestamps."""
import os
from datetime import datetime, timezone

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from shellsense.core.db import DatabaseManager


@pytest.fixture
def records(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(DatabaseManager, "_instance", None)
    db = DatabaseManager.get_instance(str(tmp_path / "records.db"))
    from shellsense.ui.widgets import ViewerTabWidget
    widget = ViewerTabWidget()
    widget.tab_widget.setCurrentIndex(2)
    yield widget, db
    widget.deleteLater()
    app.processEvents()


def test_empty_then_filtered_states(records):
    widget, db = records
    table = widget.commands_table
    assert table.rowCount() == 0 and "No commands yet" in table.empty_label.text()

    db.save_entry("command", "logs", "docker compose logs", sync_json=False)
    widget.refresh_commands()
    assert table.empty_label.isHidden()

    widget.search_filter.setText("zzz")
    assert not table.empty_label.isHidden() and "zzz" in table.empty_label.text()


def test_edit_and_delete_need_a_visible_selection(records):
    widget, db = records
    db.save_entry("command", "logs", "docker compose logs", sync_json=False)
    widget.refresh_commands()
    assert not widget.del_btn.isEnabled()
    widget.commands_table.selectRow(0)
    assert widget.del_btn.isEnabled() and widget.edit_btn.isEnabled()
    widget.search_filter.setText("zzz")
    assert not widget.del_btn.isEnabled()


def test_timestamps_are_local(records):
    widget, _ = records
    now = datetime.now(timezone.utc)
    shown = widget._format_updated(now.strftime("%Y-%m-%d %H:%M:%S"))
    assert shown == f"Today {now.astimezone():%H:%M}"
    assert widget._format_updated("junk") == "junk"
