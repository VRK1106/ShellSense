import os
import sys
import threading
from enum import Enum, auto
from typing import Optional
from datetime import datetime, timezone
from PyQt6.QtWidgets import (QStyleFactory, 
    QScrollArea, QLabel, QFrame, QLineEdit, QHBoxLayout, QVBoxLayout,
    QListWidget, QListWidgetItem, QSizePolicy, QFileDialog, QTabWidget,
    QTableWidget, QTableWidgetItem, QHeaderView, QMenu, QApplication, QDialog,
    QPushButton, QCheckBox, QComboBox, QWidget
)
from PyQt6.QtCore import Qt, QPoint, QEvent, pyqtSignal, QThread, QTimer
from PyQt6.QtGui import QFont, QMouseEvent, QKeyEvent, QColor, QShortcut, QKeySequence
from shellsense.core.logger import logger

_ACTIVE_INFERENCE_WORKERS: set[QThread] = set()


DEFAULT_SHELL = "PowerShell (powershell.exe)"


def build_shell_command(cmd_str: str, shell_choice: str) -> list[str]:
    choice = shell_choice.lower()
    if "cmd.exe" in choice or "command prompt" in choice:
        return ["cmd.exe", "/c", cmd_str]
    if "bash.exe" in choice or "git bash" in choice:
        return ["bash.exe", "-c", cmd_str]
    if "wsl" in choice:
        return ["wsl.exe", "sh", "-c", cmd_str]
    return ["powershell.exe", "-NoProfile", "-Command", cmd_str]


class CommandState(Enum):
    """Explicit progressive collection cycle states for TokenizedBar."""
    IDLE = auto()
    PASSWORD_KEY = auto()
    PASSWORD_VAL = auto()
    FILE_NAME = auto()
    COMMAND_PROMPT = auto()


SLASH_ACTIONS = [
    {
        "cmd": "/vault",
        "aliases": ["/password", "/pass", "/secret"],
        "label": "🔒 /vault — Store and protect secret in Vault",
        "action": "password",
        "token": "Vault",
        "target_state": CommandState.PASSWORD_KEY,
        "placeholder": "Enter secret key name (e.g. github_token)..."
    },
    {
        "cmd": "/file",
        "aliases": ["/find", "/shortcut"],
        "label": "📁 /file — Search or inspect file shortcuts",
        "action": "file",
        "token": "File",
        "target_state": CommandState.FILE_NAME,
        "placeholder": "Enter file name or search query (e.g. notes.txt)..."
    },
    {
        "cmd": "/command",
        "aliases": ["/cmd", "/exec", "/run"],
        "label": "⚡ /command — Execute a shell or system command",
        "action": "command",
        "token": "Command",
        "target_state": CommandState.COMMAND_PROMPT,
        "placeholder": "Enter shell command to execute (e.g. ping google.com)..."
    }
]


class PromptInferenceWorker(QThread):
    """
    Dedicated background QThread for local model inference.
    Executes intent classification or shell syntax generation without freezing the PyQt main thread.
    """
    started_inference = pyqtSignal(str)
    intent_candidates_ready = pyqtSignal(str, list)
    command_syntax_ready = pyqtSignal(str, str)
    finished_inference = pyqtSignal()

    def __init__(self, query: str, state: CommandState, parent=None, request_id: int = 0):
        super().__init__(parent)
        self.query = query
        self.state = state
        self.request_id = request_id
        self._cancel_event = threading.Event()

    def cancel(self):
        """Requests cooperative cancellation without terminating the thread."""
        self._cancel_event.set()
        self.requestInterruption()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set() or self.isInterruptionRequested()

    def run(self):
        if self.is_cancelled():
            return
        self.started_inference.emit(self.query)
        try:
            from shellsense.services.local_model_service import LocalModelService
            svc = LocalModelService.get_instance()
            if self.is_cancelled():
                return

            if self.state == CommandState.IDLE:
                candidates = svc.get_ranked_intent_candidates(self.query)
                if self.is_cancelled():
                    return
                self.intent_candidates_ready.emit(self.query, candidates)

            elif self.state == CommandState.COMMAND_PROMPT:
                raw_syntax = svc.generate_shell_syntax(self.query)
                if self.is_cancelled():
                    return
                self.command_syntax_ready.emit(self.query, raw_syntax)

        except Exception as e:
            if not self.is_cancelled():
                logger.error(f"Inference worker error: {e}")
        finally:
            self.finished_inference.emit()


class ScrollableLabel(QScrollArea):
    """Scrollable label with custom styled scrollbars."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        
        self.verticalScrollBar().setStyleSheet("""
            QScrollBar:vertical {
                border: none;
                background: rgba(20, 20, 20, 150);
                width: 8px;
                margin: 0px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 60);
                min-height: 20px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 90);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                border: none;
                background: none;
                height: 0px;
            }
            QScrollBar::up-arrow:vertical, QScrollBar::down-arrow:vertical {
                border: none;
                background: none;
            }
        """)
        
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.setWidget(self.label)
        self.linkActivated = self.label.linkActivated
        
    def setText(self, text):
        self.label.setText(text)
        
    def text(self):
        return self.label.text() if hasattr(self, 'label') else ""
        
    def setStyleSheet(self, style):
        if hasattr(self, 'label'):
            self.label.setStyleSheet(style)
        else:
            super().setStyleSheet(style)
        
    def setWordWrap(self, wrap):
        if hasattr(self, 'label'):
            self.label.setWordWrap(wrap)


class TokenBadge(QLabel):
    """
    Dynamic visual badge representing command modes, filters, or entity tokens.
    Renders with high-precision padding and zero layout jitter.
    """
    clicked = pyqtSignal(str)

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.token_text = text
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("""
            QLabel {
                background-color: rgba(59, 130, 246, 0.22);
                color: #93c5fd;
                border: 1px solid rgba(59, 130, 246, 0.45);
                border-radius: 6px;
                padding: 3px 10px;
                font-size: 12px;
                font-weight: 600;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Inter', -apple-system, sans-serif;
            }
            QLabel:hover {
                background-color: rgba(59, 130, 246, 0.35);
                border: 1px solid rgba(59, 130, 246, 0.75);
                color: #ffffff;
            }
        """)

    def mousePressEvent(self, event: QMouseEvent):
        super().mousePressEvent(event)
        self.clicked.emit(self.token_text)


class TokenizedLineEdit(QLineEdit):
    """
    Frameless, transparent line edit that routes arrow keys to SuggestionsDropdown,
    and captures Backspace on empty string and Escape to trigger state transitions.
    """
    def __init__(self, bar: 'TokenizedBar', parent=None):
        super().__init__(parent)
        self.bar = bar
        self.setFrame(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #f8fafc;
                font-size: 14px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Inter', -apple-system, sans-serif;
                padding: 2px 6px 4px 6px;
                min-height: 32px;
                selection-background-color: rgba(59, 130, 246, 0.5);
            }
            QLineEdit:focus {
                outline: none;
            }
        """)
        self.ensurePolished()
        self.setMinimumHeight(max(34, self.fontMetrics().height() + 12))

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        dropdown = self.bar._dropdown

        # 1. Forward Up/Down arrows and Enter navigation to SuggestionsDropdown if open
        if dropdown is not None and dropdown.isVisible():
            if key == Qt.Key.Key_Down:
                dropdown.navigate_down()
                return
            elif key == Qt.Key.Key_Up:
                dropdown.navigate_up()
                return
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if dropdown.current_text():
                    dropdown.select_current()
                    return

        # 2. Handle Enter / Return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.bar.handle_enter_pressed()
            return

        # 3. Map Backspace on an empty string to remove most recent TokenBadge & step state backward
        if key == Qt.Key.Key_Backspace and not self.text():
            self.bar.handle_backspace_on_empty()
            return

        # 4. Map Escape to dismiss floating dropdown first, or clear tokens/reset state
        if key == Qt.Key.Key_Escape:
            if dropdown is not None and dropdown.isVisible():
                dropdown.hide()
                return
            self.bar.handle_escape_pressed()
            return

        super().keyPressEvent(event)


class TokenizedBar(QFrame):
    """
    Composite input frame hosting dynamic TokenBadge tags on the left
    and an expanding frameless QLineEdit on the right.
    Maintains progressive collection cycles via CommandState in-memory.
    """
    state_changed = pyqtSignal(object)       # Emits CommandState
    command_collected = pyqtSignal(dict)      # Emits completed in-memory payload
    entry_saved = pyqtSignal(str, str, str)   # (category, key, value) - signals persistence
    intent_selected = pyqtSignal(dict)        # Emits selected natural language intent candidate
    token_added = pyqtSignal(str)
    token_removed = pyqtSignal(str)
    text_changed = pyqtSignal(str)
    return_pressed = pyqtSignal()
    textChanged = text_changed
    returnPressed = return_pressed
    backspace_on_empty = pyqtSignal()

    DEFAULT_PLACEHOLDER = "Type a command, math, or conversion..."

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = CommandState.IDLE
        self._tokens = []
        self._dropdown = None
        self._collected_data = {}
        self.file_dialog_func = QFileDialog.getOpenFileName
        self.entry_saved.connect(self._persist_to_sqlite)

        # Dedicated QThread worker and debounce timer for model inference
        self._inference_worker = None
        self._inference_request_id = 0
        self._inference_timer = QTimer(self)
        self._inference_timer.setSingleShot(True)
        self._inference_timer.setInterval(150)
        self._inference_timer.timeout.connect(self._trigger_background_inference)

        self.initUI()

    def _persist_to_sqlite(self, category: str, key: str, value: str):
        """Auto-persists completed cycles directly to SQLite database."""
        try:
            from shellsense.core.db import DatabaseManager
            db = DatabaseManager.get_instance()
            if not db.save_entry(category, key, value):
                logger.warning(f"Failed to persist entry [{category}]")
        except Exception as e:
            logger.error(f"Error persisting entry [{category}]: {e}")

    def initUI(self):
        self.setObjectName("TokenizedBar")
        
        # Zero-margin horizontal layout for tight alignment without jitter
        self.main_layout = QHBoxLayout(self)
        self.main_layout.setContentsMargins(10, 2, 10, 2)
        self.main_layout.setSpacing(8)

        # Sleek search icon on the far left
        self.search_icon = QLabel("🔍", self)
        self.search_icon.setStyleSheet("color: rgba(255, 255, 255, 0.45); font-size: 13px; background: transparent; border: none;")
        self.main_layout.addWidget(self.search_icon)

        # Dynamic tokens container on the left
        self.tokens_layout = QHBoxLayout()
        self.tokens_layout.setContentsMargins(0, 0, 0, 0)
        self.tokens_layout.setSpacing(6)
        self.main_layout.addLayout(self.tokens_layout)

        # Frameless, transparent text field stretching across the remaining space
        self.input_field = TokenizedLineEdit(self, self)
        self.input_field.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
        self.main_layout.addWidget(self.input_field)

        # Connect text change to slash-trigger detection
        self.input_field.textChanged.connect(self._on_text_changed)

        # Seamless spotlight styling - borderless and transparent so outer container is the single unified frame
        self.setStyleSheet("""
            QFrame#TokenizedBar {
                background: transparent;
                border: none;
                min-height: 44px;
            }
        """)

    def set_dropdown(self, dropdown):
        """Binds a SuggestionsDropdown to handle key navigation and suggestion selection."""
        self._dropdown = dropdown
        if self._dropdown is not None:
            self._dropdown.suggestion_selected.connect(self.handle_suggestion_selected)
            self._dropdown.candidate_selected.connect(self.handle_candidate_selected)

    def mousePressEvent(self, event: QMouseEvent):
        """Ensures clicking any margin or empty space within the frame routes focus to the input."""
        super().mousePressEvent(event)
        self.input_field.setFocus()

    # --- Slash Trigger & Model Inference Pipeline ---

    def _cancel_inference_worker(self):
        if self._inference_worker is not None and self._inference_worker.isRunning():
            self._inference_worker.cancel()

    def _cleanup_inference_worker(self, worker: PromptInferenceWorker):
        _ACTIVE_INFERENCE_WORKERS.discard(worker)
        if self._inference_worker is worker:
            self._inference_worker = None

    def _on_text_changed(self, text: str):
        self.text_changed.emit(text)
        self._inference_timer.stop()
        self._inference_request_id += 1
        self._cancel_inference_worker()
        trimmed = text.strip()

        # 1. Slash-trigger detection only active in IDLE state with leading '/'
        if self.state == CommandState.IDLE and trimmed.startswith("/"):
            query = trimmed.lower()
            matches = []
            for item in SLASH_ACTIONS:
                all_triggers = [item["cmd"]] + item["aliases"]
                if any(t.startswith(query) or query.startswith(t) for t in all_triggers) or query in item["label"].lower():
                    matches.append(item["label"])

            if matches and self._dropdown is not None:
                self._dropdown._current_candidates = []
                self._dropdown.show_suggestions(matches)
                if self._dropdown.count() > 0 and self._dropdown.currentRow() < 0:
                    self._dropdown.setCurrentRow(0)
            elif self._dropdown is not None:
                self._dropdown.hide()
            return

        # 2. Non-prefixed natural language in IDLE -> Trigger QThread Intent Classifier
        if self.state == CommandState.IDLE:
            if self._dropdown is not None and len(trimmed) >= 2 and not self._tokens:
                self._inference_timer.start(150)
            elif self._dropdown is not None:
                self._dropdown.hide()
            return

        # 3. Free-form command prompt in COMMAND_PROMPT -> Trigger QThread Syntax Generator
        if self.state == CommandState.COMMAND_PROMPT:
            if self._dropdown is not None and len(trimmed) >= 3 and not ("=" in trimmed or ":" in trimmed):
                self._inference_timer.start(150)
            elif self._dropdown is not None:
                self._dropdown.hide()
            return

    def _trigger_background_inference(self):
        text = self.input_field.text().strip()
        if not text:
            return

        # Show non-blocking UI loader in SuggestionsDropdown immediately
        if self._dropdown is not None:
            if self.state == CommandState.IDLE:
                self._dropdown.show_loader("⚡ Analyzing natural language intent...")
            elif self.state == CommandState.COMMAND_PROMPT:
                self._dropdown.show_loader("⚡ Generating verified shell syntax...")

        self._cancel_inference_worker()
        self._inference_request_id += 1
        req_id = self._inference_request_id

        worker = PromptInferenceWorker(text, self.state, parent=None, request_id=req_id)
        self._inference_worker = worker
        _ACTIVE_INFERENCE_WORKERS.add(worker)
        worker.intent_candidates_ready.connect(self._handle_worker_intent_candidates)
        worker.command_syntax_ready.connect(self._handle_worker_command_syntax)
        worker.finished.connect(lambda w=worker: self._cleanup_inference_worker(w))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _handle_worker_intent_candidates(self, query: str, candidates: list):
        sender = self.sender()
        req_id = getattr(sender, "request_id", None)
        self._on_intent_candidates_ready(query, candidates, request_id=req_id)

    def _handle_worker_command_syntax(self, query: str, raw_syntax: str):
        sender = self.sender()
        req_id = getattr(sender, "request_id", None)
        self._on_command_syntax_ready(query, raw_syntax, request_id=req_id)

    def _on_intent_candidates_ready(self, query: str, candidates: list, request_id: Optional[int] = None):
        if request_id is not None and request_id != self._inference_request_id:
            return
        if self.state != CommandState.IDLE:
            return
        current_text = self.input_field.text().strip()
        if current_text == query and self._dropdown is not None:
            if candidates:
                self._dropdown.show_intent_candidates(candidates)
            else:
                self._dropdown.hide()

    def _on_command_syntax_ready(self, query: str, raw_syntax: str, request_id: Optional[int] = None):
        if request_id is not None and request_id != self._inference_request_id:
            return
        if self.state != CommandState.COMMAND_PROMPT:
            return
        current_text = self.input_field.text().strip()
        if current_text == query and self._dropdown is not None:
            if raw_syntax:
                candidates = [{
                    "label": f"⚡ Shell: {raw_syntax}",
                    "command": raw_syntax,
                    "title": "Generated Shell Command",
                    "type": "shell_syntax"
                }]
                self._dropdown.show_intent_candidates(candidates)
            else:
                self._dropdown.hide()

    def handle_candidate_selected(self, candidate: dict):
        """Processes accepted smart suggestion (intent candidate, direct eval, or shell syntax)."""
        cand_type = candidate.get("type")
        if cand_type == "locked_snippet":
            # Protected snippet: DO NOT copy raw ciphertext, let interface prompt for Master Password
            if self._dropdown is not None:
                self._dropdown.hide()
            self.intent_selected.emit(candidate)
            return
        elif cand_type == "direct_eval":
            # Direct calculation / conversion / plain snippet: copy to clipboard & notify interface
            res = candidate.get("result", candidate.get("command", ""))
            try:
                from PyQt6.QtWidgets import QApplication
                clipboard = QApplication.clipboard()
                if clipboard and res:
                    clipboard.setText(str(res))
            except Exception:
                pass
            if self._dropdown is not None:
                self._dropdown.hide()
            self.intent_selected.emit(candidate)
        elif cand_type == "direct_action":
            # Direct action (e.g. timers, download open)
            if self._dropdown is not None:
                self._dropdown.hide()
            self.intent_selected.emit(candidate)
        elif cand_type == "shell_syntax":
            # Populate line edit with verified shell command
            cmd = candidate.get("command", "")
            self.input_field.setText(cmd)
            self.input_field.setCursorPosition(len(cmd))
            if self._dropdown is not None:
                self._dropdown.hide()
        else:
            # User accepted an intent candidate in IDLE
            self.clear_tokens()
            icon = candidate.get("icon", "⚡")
            title = candidate.get("title", candidate.get("intent", "Action"))
            cmd = candidate.get("command", "")
            self.add_token(f"{icon} {title}")
            self.input_field.setText(cmd)
            self.input_field.setCursorPosition(len(cmd))
            self.intent_selected.emit(candidate)
            if self._dropdown is not None:
                self._dropdown.hide()

    def handle_suggestion_selected(self, label: str):
        """Pushes the corresponding token badge and steps state forward upon suggestion selection."""
        selected_action = None
        for item in SLASH_ACTIONS:
            if item["label"] == label or item["cmd"] in label.lower() or any(alias in label.lower() for alias in item["aliases"]):
                selected_action = item
                break

        if not selected_action:
            for item in SLASH_ACTIONS:
                if item["cmd"] in self.input_field.text().lower():
                    selected_action = item
                    break

        if selected_action:
            self.transition_to(selected_action["target_state"], selected_action)

    # --- State Machine Transitions ---

    def transition_to(self, new_state: CommandState, action_meta: dict = None):
        """Manages state transitions, token badge creation, and input field configuration."""
        self._inference_timer.stop()
        self._inference_request_id += 1
        self._cancel_inference_worker()
        self.state = new_state
        if self._dropdown is not None:
            self._dropdown.hide()

        if new_state == CommandState.IDLE:
            self.clear_tokens()
            self.input_field.clear()
            self.input_field.setEchoMode(QLineEdit.EchoMode.Normal)
            self.input_field.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
            self._collected_data = {}

        elif new_state == CommandState.PASSWORD_KEY:
            self.clear_tokens()
            token_name = action_meta.get("token", "Vault") if action_meta else "Vault"
            self.add_token(token_name)
            self.input_field.clear()
            self.input_field.setEchoMode(QLineEdit.EchoMode.Normal)
            placeholder = action_meta.get("placeholder", "Enter secret key name...") if action_meta else "Enter secret key name..."
            self.input_field.setPlaceholderText(placeholder)
            self._collected_data = {"type": "password"}

        elif new_state == CommandState.PASSWORD_VAL:
            key_name = self._collected_data.get("key", "")
            self.add_token(f"Key: {key_name}")
            self.input_field.clear()
            self.input_field.setEchoMode(QLineEdit.EchoMode.Password)
            self.input_field.setPlaceholderText("Enter secret password/value...")

        elif new_state == CommandState.FILE_NAME:
            self.clear_tokens()
            token_name = action_meta.get("token", "File") if action_meta else "File"
            self.add_token(token_name)
            self.input_field.clear()
            self.input_field.setEchoMode(QLineEdit.EchoMode.Normal)
            placeholder = action_meta.get("placeholder", "Enter file name or query...") if action_meta else "Enter file name or query..."
            self.input_field.setPlaceholderText(placeholder)
            self._collected_data = {"type": "file"}

        elif new_state == CommandState.COMMAND_PROMPT:
            self.clear_tokens()
            token_name = action_meta.get("token", "Command") if action_meta else "Command"
            self.add_token(token_name)
            self.input_field.clear()
            self.input_field.setEchoMode(QLineEdit.EchoMode.Normal)
            placeholder = action_meta.get("placeholder", "Enter command to execute...") if action_meta else "Enter command to execute..."
            self.input_field.setPlaceholderText(placeholder)
            self._collected_data = {"type": "command"}

        self.state_changed.emit(self.state)
        self.input_field.setFocus()

    # --- Keyboard Action Handlers ---

    def handle_enter_pressed(self):
        """Advances progressive state collection cycles on Enter."""
        raw_text = self.input_field.text()
        text = raw_text.strip()

        if self.state == CommandState.IDLE:
            # Check if user typed a slash command string directly
            if text.startswith("/"):
                query = text.lower()
                for item in SLASH_ACTIONS:
                    all_triggers = [item["cmd"]] + item["aliases"]
                    if query in all_triggers or any(query.startswith(a) for a in all_triggers):
                        self.transition_to(item["target_state"], item)
                        return
            if self._tokens and text:
                token_title = self._tokens[0].token_text
                self.entry_saved.emit("command", token_title, text)
                self.command_collected.emit({"type": "command", "command": text, "title": token_title})
                self.transition_to(CommandState.IDLE)
                return
            self.return_pressed.emit()

        elif self.state == CommandState.PASSWORD_KEY:
            if not text:
                return
            self._collected_data["key"] = text
            self.transition_to(CommandState.PASSWORD_VAL)

        elif self.state == CommandState.PASSWORD_VAL:
            if not raw_text:
                return
            key = self._collected_data.get("key", "").strip()
            from shellsense.ui.dialogs import VaultItemEditDialog
            dialog_parent = self.window() if (self.window() and self.window().isVisible()) else None
            dlg = VaultItemEditDialog(
                key_name=key,
                is_edit=False,
                parent=dialog_parent,
                secret_value=raw_text,
            )
            if dlg.exec() != QDialog.DialogCode.Accepted or not getattr(dlg, "encrypted_value", ""):
                self._collected_data = {}
                self.transition_to(CommandState.IDLE)
                self._notify_parent("🔒 Vault save cancelled — credential was not saved.")
                return

            final_key = dlg.key_name or key
            enc_val = dlg.encrypted_value
            self._collected_data = {}
            payload = {
                "type": "password",
                "key": final_key,
                "value": enc_val,
                "encrypted": True,
            }
            self.command_collected.emit(payload)
            self.transition_to(CommandState.IDLE)

        elif self.state == CommandState.FILE_NAME:
            if not text:
                return
            if "=" in text:
                parts = text.split("=", 1)
                shortcut_name = parts[0].strip()
                file_path = parts[1].strip()
            else:
                shortcut_name = text
                # Native OS file dialog hook
                file_path = None
                if self.file_dialog_func:
                    dialog_parent = self.window() if (self.window() and self.window().isVisible()) else None
                    res = self.file_dialog_func(
                        dialog_parent,
                        "Select Target File for Shortcut",
                        "",
                        "All Files (*.*)"
                    )
                    if isinstance(res, tuple):
                        file_path = res[0]
                    else:
                        file_path = res

            if not file_path:
                # User cancelled dialog, stay in FILE_NAME state to allow retry/cancellation
                return

            self._collected_data["shortcut_name"] = shortcut_name
            self._collected_data["file_name"] = shortcut_name
            self._collected_data["file_path"] = file_path
            self._collected_data["key"] = shortcut_name
            self._collected_data["value"] = file_path
            payload = dict(self._collected_data)
            self.entry_saved.emit("file", shortcut_name, file_path)
            self.command_collected.emit(payload)
            self.transition_to(CommandState.IDLE)

        elif self.state == CommandState.COMMAND_PROMPT:
            if not text:
                return
            cmd_text = text
            if "=" in cmd_text:
                k, v = cmd_text.split("=", 1)
                cmd_name = k.strip()
                cmd_str = v.strip()
            elif ":" in cmd_text and not cmd_text.startswith("http") and not ":\\" in cmd_text:
                k, v = cmd_text.split(":", 1)
                cmd_name = k.strip()
                cmd_str = v.strip()
            else:
                cmd_name = cmd_text.strip()
                cmd_str = cmd_text.strip()

            self._collected_data["command_name"] = cmd_name
            self._collected_data["command"] = cmd_str
            self._collected_data["key"] = cmd_name
            self._collected_data["value"] = cmd_str
            payload = dict(self._collected_data)
            self.entry_saved.emit("command", cmd_name, cmd_str)
            self.command_collected.emit(payload)
            self.transition_to(CommandState.IDLE)

    def handle_backspace_on_empty(self):
        """
        Mapped to Backspace on empty input:
        Removes the most recent TokenBadge and steps the state backward.
        """
        self.backspace_on_empty.emit()

        if self.state == CommandState.PASSWORD_VAL:
            # Step backward: remove Key token, restore previous key text, return to PASSWORD_KEY
            self.remove_last_token()
            prev_key = self._collected_data.get("key", "")
            self.state = CommandState.PASSWORD_KEY
            self.input_field.setEchoMode(QLineEdit.EchoMode.Normal)
            self.input_field.setText(prev_key)
            self.input_field.setPlaceholderText("Enter secret key name (e.g. github_token)...")
            self.state_changed.emit(self.state)

        elif self.state == CommandState.PASSWORD_KEY:
            # Step backward to IDLE
            self.remove_last_token()
            self.state = CommandState.IDLE
            self.input_field.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
            self._collected_data = {}
            self.state_changed.emit(self.state)

        elif self.state in (CommandState.FILE_NAME, CommandState.COMMAND_PROMPT):
            # Step backward to IDLE
            self.remove_last_token()
            self.state = CommandState.IDLE
            self.input_field.setPlaceholderText(self.DEFAULT_PLACEHOLDER)
            self._collected_data = {}
            self.state_changed.emit(self.state)

        elif self.state == CommandState.IDLE:
            if self._tokens:
                self.remove_last_token()

    def handle_escape_pressed(self):
        """
        Mapped to Escape:
        Clears tokens, hides suggestions, and returns state to IDLE.
        """
        if self._dropdown is not None and self._dropdown.isVisible():
            self._dropdown.hide()
        self.transition_to(CommandState.IDLE)

    # --- Token Management API ---

    def add_token(self, text: str) -> TokenBadge:
        """Appends a new TokenBadge tag on the left."""
        badge = TokenBadge(text, self)
        self._tokens.append(badge)
        self.tokens_layout.addWidget(badge)
        self.token_added.emit(text)
        return badge

    def remove_token(self, badge: TokenBadge) -> bool:
        """Removes a specific TokenBadge widget."""
        if badge in self._tokens:
            self._tokens.remove(badge)
            self.tokens_layout.removeWidget(badge)
            text = badge.token_text
            badge.deleteLater()
            self.token_removed.emit(text)
            return True
        return False

    def remove_last_token(self) -> bool:
        """Removes the rightmost token."""
        if self._tokens:
            return self.remove_token(self._tokens[-1])
        return False

    def clear_tokens(self):
        """Clears all tokens."""
        for badge in list(self._tokens):
            self.remove_token(badge)

    def tokens(self) -> list[str]:
        """Returns the list of current token strings."""
        return [b.token_text for b in self._tokens]

    # --- Input Field Passthroughs ---

    def text(self) -> str:
        return self.input_field.text()

    def setText(self, text: str):
        self.input_field.setText(text)

    def _notify_parent(self, text: str):
        parent = self.parent()
        while parent:
            if hasattr(parent, 'show_result_message'):
                parent.show_result_message(text, show_actions=True, auto_hide=False)
                return
            parent = parent.parent()

    def clear(self):
        self._inference_timer.stop()
        self._inference_request_id += 1
        self._cancel_inference_worker()
        self.input_field.clear()
        self.clear_tokens()

    def setFocus(self):
        self.input_field.setFocus()

    def placeholderText(self) -> str:
        return self.input_field.placeholderText()

    def setPlaceholderText(self, text: str):
        self.input_field.setPlaceholderText(text)

    def blockSignals(self, b: bool):
        self.input_field.blockSignals(b)
        return super().blockSignals(b)

    def installEventFilter(self, filter_obj):
        self.input_field.installEventFilter(filter_obj)
        super().installEventFilter(filter_obj)

    def setEchoMode(self, mode):
        self.input_field.setEchoMode(mode)

    def selectAll(self):
        self.input_field.selectAll()

    def setCursorPosition(self, pos: int):
        self.input_field.setCursorPosition(pos)


class SuggestionsDropdown(QListWidget):
    """
    Floating, frameless popup anchored to the bottom edge of TokenizedBar using mapToGlobal.
    Uses Qt.WindowType.ToolTip / WA_ShowWithoutActivating to prevent stealing keyboard focus.
    """
    suggestion_selected = pyqtSignal(str)
    candidate_selected = pyqtSignal(dict)

    def __bool__(self):
        # Override PyQt default len(self) > 0 evaluation so an empty dropdown is never treated as falsy
        return True

    def __init__(self, target_bar: TokenizedBar, parent=None):
        super().__init__(parent)
        self.target_bar = target_bar
        self._current_candidates = []
        if self.target_bar is not None:
            self.target_bar.set_dropdown(self)

        # Configure as a floating, frameless tool window
        self.setWindowFlags(
            Qt.WindowType.ToolTip | 
            Qt.WindowType.FramelessWindowHint
        )
        # Ensure showing does not deactivate or steal focus from TokenizedBar
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        
        self.setStyleSheet("""
            QListWidget {
                background-color: rgba(18, 20, 28, 0.96);
                border: 1px solid rgba(59, 130, 246, 0.45);
                border-radius: 8px;
                padding: 4px;
                color: #e2e8f0;
                font-family: 'Segoe UI', 'Inter', -apple-system, sans-serif;
                font-size: 13px;
                outline: none;
            }
            QListWidget::item {
                padding: 7px 12px;
                border-radius: 6px;
                margin: 1px 0px;
                color: #e2e8f0;
            }
            QListWidget::item:hover, QListWidget::item:selected {
                background-color: rgba(59, 130, 246, 0.28);
                color: #ffffff;
                font-weight: 500;
            }
        """)

        self.itemClicked.connect(self._on_item_clicked)

    def reposition(self):
        """Aligns dropdown directly underneath the TokenizedBar via mapToGlobal."""
        if not self.target_bar or not self.target_bar.isVisible():
            return
        
        # Calculate bottom-left edge coordinates in global screen space
        bottom_left = self.target_bar.mapToGlobal(QPoint(0, self.target_bar.height() + 3))
        self.move(bottom_left)
        self.setFixedWidth(self.target_bar.width())

    def show_loader(self, message: str = "⚡ Analyzing natural language intent..."):
        """Displays a non-blocking UI loader directly inside SuggestionsDropdown."""
        self.clear()
        self._current_candidates = []
        loader_item = QListWidgetItem(message)
        loader_item.setFlags(Qt.ItemFlag.NoItemFlags)
        loader_item.setForeground(QColor("#93c5fd"))
        self.addItem(loader_item)
        self.reposition()
        self.setFixedHeight(48)
        self.show()
        if self.target_bar:
            self.target_bar.input_field.setFocus()

    def show_suggestions(self, items: list[str]):
        """Populates suggestions and displays floating dropdown without stealing focus."""
        if not items:
            self.hide()
            return

        self.clear()
        self._current_candidates = []
        for item in items:
            self.addItem(item)

        self.reposition()

        # Dynamic height calculation capped at 6 rows
        item_count = min(len(items), 6)
        row_height = 34
        self.setFixedHeight(item_count * row_height + 10)

        self.show()
        # Keep keyboard focus firmly on the target text input
        if self.target_bar:
            self.target_bar.input_field.setFocus()

    def show_intent_candidates(self, candidates: list[dict]):
        """Displays ranked intent candidates or generated shell command."""
        if not candidates:
            self.hide()
            return

        self.clear()
        self._current_candidates = list(candidates)
        for c in candidates:
            label = c.get("label") or c.get("title") or str(c)
            self.addItem(label)

        self.reposition()

        item_count = min(len(candidates), 6)
        row_height = 36
        self.setFixedHeight(item_count * row_height + 10)
        self.setCurrentRow(0)

        self.show()
        if self.target_bar:
            self.target_bar.input_field.setFocus()

    def navigate_down(self):
        """Moves selected row down while maintaining focus on input field."""
        count = self.count()
        if count == 0:
            return
        current = self.currentRow()
        next_row = (current + 1) % count
        self.setCurrentRow(next_row)

    def navigate_up(self):
        """Moves selected row up while maintaining focus on input field."""
        count = self.count()
        if count == 0:
            return
        current = self.currentRow()
        prev_row = (current - 1 + count) % count
        self.setCurrentRow(prev_row)

    def current_text(self) -> str:
        item = self.currentItem()
        return item.text() if item else ""

    def select_current(self):
        item = self.currentItem()
        if not item or not (item.flags() & Qt.ItemFlag.ItemIsSelectable):
            return

        idx = self.currentRow()
        if idx >= 0:
            if self._current_candidates and idx < len(self._current_candidates):
                candidate = self._current_candidates[idx]
                self.candidate_selected.emit(candidate)
                self.hide()
                return

        text = item.text()
        if text:
            self.suggestion_selected.emit(text)
            self.hide()
            if self.target_bar:
                self.target_bar.input_field.setFocus()

    def _on_item_clicked(self, item):
        if not item or not (item.flags() & Qt.ItemFlag.ItemIsSelectable):
            return

        idx = self.row(item)
        if idx >= 0:
            if self._current_candidates and idx < len(self._current_candidates):
                candidate = self._current_candidates[idx]
                self.candidate_selected.emit(candidate)
                self.hide()
                return

        text = item.text()
        if text:
            self.suggestion_selected.emit(text)
            self.hide()
            if self.target_bar:
                self.target_bar.input_field.setFocus()


class ViewerTabWidget(QFrame):
    """
    Modern glassmorphic Command & Storage Hub hosting:
    - Search / Filter bar across all entries
    - Add New Item button (contextual to active tab)
    - Edit Selected Item button
    - Delete Selected Item button
    - Tab 1: Snippets (unencrypted rows of vault_passwords)
    - Tab 2: File Shortcuts (file_shortcuts)
    - Tab 3: Terminal Commands (terminal_commands)
    - Tab 4: Passwords (encrypted rows of vault_passwords)
    - Tab 5: Preferences & Backup (settings, shell selector, JSON export/restore)
    """
    entry_deleted = pyqtSignal(str, str) # (category, key)
    hotkey_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.initUI()
        self.connect_db()
        self.refresh_all()

    def initUI(self):
        self.setObjectName("ViewerTabWidget")
        self.setStyleSheet("""
            QFrame#ViewerTabWidget {
                background: transparent;
                border: none;
            }
            QTabWidget::pane {
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 10px;
                background-color: rgba(15, 17, 24, 0.95);
            }
            QTabBar {
                qproperty-drawBase: 0;
                border: none;
                margin-bottom: 6px;
            }
            QTabBar::tab {
                background: transparent;
                color: #94a3b8;
                padding: 6px 12px;
                border-radius: 7px;
                margin-right: 4px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', -apple-system, sans-serif;
                font-size: 12px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: rgba(255, 255, 255, 0.09);
                color: #f8fafc;
            }
            QTabBar::tab:hover:!selected {
                background: rgba(255, 255, 255, 0.05);
                color: #e2e8f0;
            }
            QTableWidget {
                background-color: transparent;
                border: none;
                color: #e2e8f0;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', -apple-system, sans-serif;
                font-size: 12px;
                selection-background-color: rgba(59, 130, 246, 0.25);
                selection-color: #ffffff;
                outline: none;
            }
            QTableWidget::item {
                padding: 7px 10px;
                border-bottom: 1px solid rgba(255, 255, 255, 0.04);
            }
            QHeaderView {
                background-color: transparent;
            }
            QTableCornerButton::section {
                background-color: transparent;
                border: none;
            }
            QHeaderView::section {
                background-color: transparent;
                color: #94a3b8;
                padding: 6px 10px;
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.08);
                font-weight: 600;
                font-size: 11px;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 5px;
                margin: 2px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 0.15);
                border-radius: 2px;
                min-height: 20px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 0.3);
            }
        """)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(8)

        # 1. Top Management Toolbar
        toolbar_layout = QHBoxLayout()
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(8)

        self.search_filter = QLineEdit(self)
        self.search_filter.setPlaceholderText("Search snippets")
        self.search_filter.setClearButtonEnabled(True)
        self.search_filter.setStyleSheet("""
            QLineEdit {
                background: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 7px;
                color: #ffffff;
                font-size: 12px;
                padding: 5px 12px;
                min-height: 22px;
            }
            QLineEdit:focus {
                border-color: #3b82f6;
                background: rgba(255, 255, 255, 0.07);
            }
        """)
        self.search_filter.textChanged.connect(self._on_filter_changed)
        toolbar_layout.addWidget(self.search_filter, stretch=1)

        self.add_btn = QPushButton("Add", self)
        self.add_btn.setStyleSheet("""
            QPushButton {
                background-color: #2563eb;
                border: none;
                border-radius: 7px;
                color: #ffffff;
                font-size: 12px;
                font-weight: 600;
                padding: 5px 14px;
            }
            QPushButton:hover {
                background-color: #1d4ed8;
            }
        """)
        self.add_btn.clicked.connect(self._on_add_clicked)
        toolbar_layout.addWidget(self.add_btn)

        self.edit_btn = QPushButton("Edit", self)
        self.edit_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 7px;
                color: #e2e8f0;
                font-size: 12px;
                font-weight: 500;
                padding: 5px 12px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.08);
                color: #ffffff;
            }
            QPushButton:disabled {
                background-color: transparent;
                color: #64748b;
            }
        """)
        self.edit_btn.clicked.connect(self._on_edit_clicked)
        toolbar_layout.addWidget(self.edit_btn)

        self.del_btn = QPushButton("Delete", self)
        self.del_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 7px;
                color: #e2e8f0;
                font-size: 12px;
                font-weight: 500;
                padding: 5px 12px;
            }
            QPushButton:hover {
                background-color: rgba(239, 68, 68, 0.25);
                border-color: rgba(239, 68, 68, 0.5);
                color: #fca5a5;
            }
            QPushButton:disabled {
                background-color: transparent;
                border-color: rgba(255, 255, 255, 0.08);
                color: #64748b;
            }
        """)
        self.del_btn.clicked.connect(self._on_delete_selected_clicked)
        toolbar_layout.addWidget(self.del_btn)

        self.refresh_btn = QPushButton("Refresh", self)
        self.refresh_btn.setToolTip("Refresh data")
        self.refresh_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 7px;
                color: #94a3b8;
                font-size: 12px;
                padding: 5px 8px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.08);
                color: #ffffff;
            }
        """)
        self.refresh_btn.clicked.connect(self.refresh_all)
        toolbar_layout.addWidget(self.refresh_btn)

        self.add_btn.setToolTip("Add an item to this tab")
        self.edit_btn.setToolTip("Edit the selected row")
        self.del_btn.setToolTip("Delete the selected row (Del)")
        for btn in (self.add_btn, self.edit_btn, self.del_btn, self.refresh_btn):
            btn.setMinimumHeight(30)
        # Del deletes the selected row, but never while the user is typing in the filter box.
        del_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self)
        del_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        del_shortcut.activated.connect(lambda: self._on_delete_selected_clicked() if self.del_btn.isEnabled() and not self.search_filter.hasFocus() else None)

        main_layout.addLayout(toolbar_layout)

        # 2. Central Tab Widget
        self.tab_widget = QTabWidget(self)

        # Tab 0: Snippets
        self.snippets_table = self._create_table(["Name", "Text", "Modified"])
        self.snippets_table.itemActivated.connect(self._on_snippet_double_clicked)
        self.snippets_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.snippets_table.customContextMenuRequested.connect(self._on_snippet_context_menu)
        self.tab_widget.addTab(self.snippets_table, "Snippets")

        # Tab 1: File Shortcuts
        self.shortcuts_table = self._create_table(["Name", "Target", "Modified"])
        self.shortcuts_table.itemActivated.connect(self._on_shortcut_double_clicked)
        self.shortcuts_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.shortcuts_table.customContextMenuRequested.connect(self._on_shortcut_context_menu)
        self.tab_widget.addTab(self.shortcuts_table, "Files")

        # Tab 2: Terminal Commands
        self.commands_table = self._create_table(["Name", "Command", "Modified"])
        self.commands_table.itemActivated.connect(self._on_command_double_clicked)
        self.commands_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.commands_table.customContextMenuRequested.connect(self._on_command_context_menu)
        self.tab_widget.addTab(self.commands_table, "Commands")

        # Tab 3: Vault Passwords
        self.vault_table = self._create_table(["Name", "Status", "Modified"])
        self.vault_table.itemActivated.connect(self._on_vault_double_clicked)
        self.vault_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.vault_table.customContextMenuRequested.connect(self._on_vault_context_menu)
        self.tab_widget.addTab(self.vault_table, "Passwords")

        # Tab 4: Preferences & Backup
        self.settings_tab = self._create_settings_tab()
        self.tab_widget.addTab(self.settings_tab, "Preferences && Backup")

        main_layout.addWidget(self.tab_widget)

        # 3. Bottom Hints Bar
        self.hint_label = QLabel(self._HINTS[0], self)
        self.hint_label.setStyleSheet("color: #94a3b8; font-size: 11px; padding: 2px 4px; border: none;")
        main_layout.addWidget(self.hint_label)

        # Connect currentChanged signal after all UI child widgets are created
        self.tab_widget.currentChanged.connect(self._on_tab_changed)
        for table in self._tables():
            table.itemSelectionChanged.connect(self._sync_actions)
        self._sync_actions()

    # One entry per tab, in tab order. _HINTS has one more, for the preferences tab.
    _HINTS = (
        "Enter or double-click to copy  •  Right-click for more",
        "Enter or double-click to open  •  Right-click for more",
        "Enter or double-click to run  •  Right-click for more",
        "Enter or double-click to unlock  •  Right-click for more",
        "Startup, shell and backup settings are stored on this computer",
    )
    _NOUNS = ("snippets", "files", "commands", "passwords")
    _EMPTY = (
        "No snippets yet. Press Add to save text you use often.\n"
        "Example: save your address as home, then type copy home in the bar.",
        "No files yet. Press Add to link a file or folder.\n"
        "Example: link your CV as resume, then type open resume in the bar.",
        "No commands yet. Press Add to save one.\n"
        "Example: save ipconfig /flushdns as flush dns, then double-click it here.",
        "No passwords yet. Press Add to store one, encrypted.\n"
        "Example: save it as wifi password, then type copy wifi password in the bar.",
    )

    def _create_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        # Fusion: the native style paints accent bars inside every selected cell.
        style = QStyleFactory.create("Fusion")
        if style:
            style.setParent(table)
            table.setStyle(style)
        hdr = table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setHighlightSections(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.resizeSection(0, 160)
        hdr.setMinimumSectionSize(110)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(36)
        table.setShowGrid(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)

        empty = QLabel(table.viewport())
        empty.setObjectName("EmptyState")
        empty.setTextFormat(Qt.TextFormat.PlainText)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        empty.setStyleSheet("color: #94a3b8; font-size: 13px; background: transparent; border: none;")
        empty.setVisible(False)
        QVBoxLayout(table.viewport()).addWidget(empty)
        table.empty_label = empty
        return table

    def _tables(self):
        return (self.snippets_table, self.shortcuts_table, self.commands_table, self.vault_table)

    def _sync_empty_state(self, table: QTableWidget):
        """Show why a table has no visible rows: nothing saved, or nothing matching."""
        idx = self._tables().index(table)
        total = table.rowCount()
        hidden = sum(table.isRowHidden(r) for r in range(total))
        if total == 0:
            table.empty_label.setText(self._EMPTY[idx])
        elif hidden == total:
            table.empty_label.setText(f"No {self._NOUNS[idx]} match “{self.search_filter.text().strip()}”.")
        table.empty_label.setVisible(total == hidden)

    def _sync_actions(self):
        idx = self.tab_widget.currentIndex()
        selected = False
        if 0 <= idx < len(self._NOUNS):
            table = self._tables()[idx]
            row = table.currentRow()
            selected = row >= 0 and bool(table.selectedItems()) and not table.isRowHidden(row)
        self.edit_btn.setEnabled(selected)
        self.del_btn.setEnabled(selected)

    @staticmethod
    def _format_updated(value) -> str:
        """SQLite stores UTC; show it in local time."""
        try:
            stamp = datetime.fromisoformat(str(value)[:19]).replace(tzinfo=timezone.utc).astimezone()
        except ValueError:
            return str(value or "")[:16]
        if stamp.date() == datetime.now().date():
            return f"Today {stamp:%H:%M}"
        return f"{stamp:%d %b %Y}"

    def _create_settings_tab(self) -> QWidget:
        panel = QWidget()
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 14, 18, 14)
        panel_layout.setSpacing(14)

        # Section 1: System Integration
        sec1_title = QLabel("SYSTEM & LAUNCHER", panel)
        sec1_title.setStyleSheet("color: #93c5fd; font-size: 11px; font-weight: bold; letter-spacing: 0.5px;")
        panel_layout.addWidget(sec1_title)

        self.startup_checkbox = QCheckBox("Launch ShellSense automatically at Windows startup", panel)
        from shellsense.core import startup
        self.startup_checkbox.setChecked(startup.is_enabled())
        self.startup_checkbox.setStyleSheet("""
            QCheckBox {
                color: #e2e8f0;
                font-size: 13px;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid rgba(255, 255, 255, 0.2);
                background: rgba(255, 255, 255, 0.04);
            }
            QCheckBox::indicator:checked {
                background: #2563eb;
                border-color: #3b82f6;
            }
        """)
        self.startup_checkbox.toggled.connect(self._toggle_startup)
        panel_layout.addWidget(self.startup_checkbox)

        combo_style = """
            QComboBox {
                background: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: #ffffff;
                padding: 4px 10px;
                font-size: 12px;
                min-width: 220px;
            }
            QComboBox QAbstractItemView {
                background: #1a1d27;
                color: #ffffff;
                selection-background-color: #2563eb;
            }
        """
        hotkey_row = QHBoxLayout()
        hotkey_row.setSpacing(10)
        hotkey_lbl = QLabel("Shortcut that opens ShellSense:", panel)
        hotkey_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
        hotkey_row.addWidget(hotkey_lbl)
        from shellsense.core.hotkey import HOTKEYS, current_hotkey
        self.hotkey_combo = QComboBox(panel)
        self.hotkey_combo.setAccessibleName("Shortcut that opens ShellSense")
        self.hotkey_combo.addItems(HOTKEYS)
        self.hotkey_combo.setCurrentText(current_hotkey())
        self.hotkey_combo.setStyleSheet(combo_style)
        self.hotkey_combo.currentTextChanged.connect(self._on_hotkey_changed)
        hotkey_row.addWidget(self.hotkey_combo)
        hotkey_row.addStretch()
        panel_layout.addLayout(hotkey_row)

        # Section 2: Terminal Shell
        sec2_title = QLabel("DEFAULT COMMAND SHELL", panel)
        sec2_title.setStyleSheet("color: #93c5fd; font-size: 11px; font-weight: bold; letter-spacing: 0.5px;")
        panel_layout.addWidget(sec2_title)

        shell_row = QHBoxLayout()
        shell_row.setSpacing(10)
        shell_lbl = QLabel("Preferred Terminal Environment:", panel)
        shell_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
        shell_row.addWidget(shell_lbl)

        self.shell_combo = QComboBox(panel)
        self.shell_combo.addItems([
            "PowerShell (powershell.exe)",
            "Command Prompt (cmd.exe)",
            "Git Bash (bash.exe)",
            "WSL (wsl.exe)"
        ])
        saved_shell = self._load_preferred_shell()
        idx = self.shell_combo.findText(saved_shell)
        if idx >= 0:
            self.shell_combo.setCurrentIndex(idx)
        self.shell_combo.currentTextChanged.connect(self._on_shell_changed)
        self.shell_combo.setStyleSheet(combo_style)
        shell_row.addWidget(self.shell_combo)
        shell_row.addStretch()
        panel_layout.addLayout(shell_row)

        # Section 3: Backup & Restore
        sec3_title = QLabel("DATA BACKUP & PORTABILITY", panel)
        sec3_title.setStyleSheet("color: #93c5fd; font-size: 11px; font-weight: bold; letter-spacing: 0.5px;")
        panel_layout.addWidget(sec3_title)

        desc = QLabel("Export all snippets, files, commands and encrypted passwords into a portable backup JSON, or restore on a new machine.", panel)
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #94a3b8; font-size: 12px;")
        panel_layout.addWidget(desc)

        backup_row = QHBoxLayout()
        backup_row.setSpacing(10)

        export_btn = QPushButton("💾 Export Backup (.json)", panel)
        export_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(59, 130, 246, 0.2);
                border: 1px solid rgba(59, 130, 246, 0.5);
                border-radius: 6px;
                color: #93c5fd;
                padding: 7px 16px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(59, 130, 246, 0.35);
                color: #ffffff;
            }
        """)
        export_btn.clicked.connect(self._export_backup)
        backup_row.addWidget(export_btn)

        import_btn = QPushButton("📥 Restore from Backup (.json)", panel)
        import_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: #e2e8f0;
                padding: 7px 16px;
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.1);
                color: #ffffff;
            }
        """)
        import_btn.clicked.connect(self._import_backup)
        backup_row.addWidget(import_btn)

        backup_row.addStretch()
        panel_layout.addLayout(backup_row)
        panel_layout.addStretch()

        return panel

    def _on_tab_changed(self, idx: int):
        if hasattr(self, 'search_filter'):
            self.search_filter.clear()
        is_records = idx < len(self._NOUNS)
        for widget in (self.search_filter, self.add_btn, self.edit_btn, self.del_btn, self.refresh_btn):
            widget.setVisible(is_records)
        self.hint_label.setText(self._HINTS[idx])
        if is_records:
            self.search_filter.setPlaceholderText(f"Search {self._NOUNS[idx]}")
        self._sync_actions()

    def _on_filter_changed(self, query: str):
        idx = self.tab_widget.currentIndex()
        if not 0 <= idx < len(self._NOUNS):
            return
        table = self._tables()[idx]
        q = query.lower().strip()
        for r in range(table.rowCount()):
            match = any(
                table.item(r, c) and q in table.item(r, c).text().lower()
                for c in range(table.columnCount())
            )
            table.setRowHidden(r, bool(q) and not match)
        self._sync_empty_state(table)
        self._sync_actions()

    def _on_add_clicked(self):
        table = self.tab_widget.currentWidget()
        if table is self.snippets_table:
            from shellsense.ui.dialogs import SnippetItemEditDialog
            dlg = SnippetItemEditDialog(parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_vault()
                self._notify_parent(f"Saved. Type copy {dlg.saved_name} in the bar to use it.")
        elif table is self.vault_table:
            from shellsense.ui.dialogs import VaultItemEditDialog
            dlg = VaultItemEditDialog(parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_vault()
                self._notify_parent("🔒 Added new credential to vault.")
        elif table is self.shortcuts_table:
            from shellsense.ui.dialogs import ShortcutItemEditDialog
            dlg = ShortcutItemEditDialog(parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_shortcuts()
                self._notify_parent("📁 Added new file shortcut.")
        elif table is self.commands_table:
            from shellsense.ui.dialogs import CommandItemEditDialog
            dlg = CommandItemEditDialog(parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_commands()
                self._notify_parent("⚡ Added new terminal command.")

    def _edit_snippet(self, item: QTableWidgetItem):
        data = self._get_row_data(self.snippets_table, item)
        if not data:
            return
        from shellsense.ui.dialogs import SnippetItemEditDialog
        dlg = SnippetItemEditDialog(data["key_name"], data["encrypted_value"], is_edit=True, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh_vault()
            self._notify_parent(f"Updated snippet: {dlg.saved_name}")

    def _on_edit_clicked(self):
        table = self.tab_widget.currentWidget()
        if table is self.snippets_table:
            self._edit_snippet(self.snippets_table.currentItem())
        elif table is self.vault_table:
            item = self.vault_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.vault_table, item)
            key_name = data.get("key_name", "")
            if not key_name:
                return
            from shellsense.ui.dialogs import VaultItemEditDialog
            dlg = VaultItemEditDialog(key_name=key_name, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_vault()
                self._notify_parent(f"🔒 Updated credential: {key_name}")
        elif table is self.shortcuts_table:
            item = self.shortcuts_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.shortcuts_table, item)
            sc_name = data.get("shortcut_name", "")
            path = data.get("file_path", "")
            if not sc_name:
                return
            from shellsense.ui.dialogs import ShortcutItemEditDialog
            dlg = ShortcutItemEditDialog(shortcut_name=sc_name, file_path=path, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_shortcuts()
                self._notify_parent(f"📁 Updated shortcut: {sc_name}")
        elif table is self.commands_table:
            item = self.commands_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.commands_table, item)
            cmd_name = data.get("command_name", "")
            cmd_str = data.get("command_string", "")
            if not cmd_name:
                return
            from shellsense.ui.dialogs import CommandItemEditDialog
            dlg = CommandItemEditDialog(command_name=cmd_name, command_string=cmd_str, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_commands()
                self._notify_parent(f"⚡ Updated command: {cmd_name}")

    def _on_delete_selected_clicked(self):
        table = self.tab_widget.currentWidget()
        if table is self.snippets_table:
            k = self._get_row_data(table, table.currentItem()).get("key_name", "")
            if k:
                self._confirm_and_delete("vault", "Snippet", k, self.refresh_vault)
        elif table is self.vault_table:
            item = self.vault_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.vault_table, item)
            k = data.get("key_name", "")
            if k:
                self._confirm_and_delete("vault", "Credential", k, self.refresh_vault)
        elif table is self.shortcuts_table:
            item = self.shortcuts_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.shortcuts_table, item)
            k = data.get("shortcut_name", "")
            if k:
                self._confirm_and_delete("file", "File Shortcut", k, self.refresh_shortcuts)
        elif table is self.commands_table:
            item = self.commands_table.currentItem()
            if not item:
                return
            data = self._get_row_data(self.commands_table, item)
            k = data.get("command_name", "")
            if k:
                self._confirm_and_delete("command", "Terminal Command", k, self.refresh_commands)

    def _confirm_and_delete(self, category: str, label: str, name: str, callback):
        from shellsense.ui.dialogs import ConfirmDeleteDialog
        dlg = ConfirmDeleteDialog(label, name, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            from shellsense.core.db import DatabaseManager
            DatabaseManager.get_instance().delete_entry(category, name)
            callback()
            self._notify_parent(f"🗑️ Deleted {label.lower()}: {name}")

    def connect_db(self):
        try:
            from shellsense.core.db import DatabaseManager
            db = DatabaseManager.get_instance()
            db.entry_persisted.connect(self.on_entry_saved)
        except Exception:
            pass

    def wire_to_bar(self, bar: TokenizedBar):
        """Directly wires TokenizedBar entry_saved signal to this tab view."""
        if bar:
            bar.entry_saved.connect(self.on_entry_saved)

    def on_entry_saved(self, category: str, key: str, value: str):
        """Slot triggered whenever an entry is saved to SQLite or emitted by TokenizedBar."""
        self.refresh_tab(category)

    def refresh_tab(self, category: str = None):
        cat = (category or "").lower().strip()
        if cat in ("password", "vault"):
            self.refresh_vault()
        elif cat in ("file", "shortcut"):
            self.refresh_shortcuts()
        elif cat in ("command", "cmd", "terminal"):
            self.refresh_commands()
        else:
            self.refresh_all()

    def refresh_all(self):
        self.refresh_vault()
        self.refresh_shortcuts()
        self.refresh_commands()
        self._refresh_settings()

    def _refresh_settings(self):
        """Show what is really saved."""
        from shellsense.core import startup
        from shellsense.core.hotkey import current_hotkey
        for widget in (self.hotkey_combo, self.startup_checkbox):
            widget.blockSignals(True)
        self.hotkey_combo.setCurrentText(current_hotkey())
        self.startup_checkbox.setChecked(startup.is_enabled())
        for widget in (self.hotkey_combo, self.startup_checkbox):
            widget.blockSignals(False)

    def refresh_vault(self):
        """Snippets and passwords share one store; encrypted values are the passwords."""
        try:
            from shellsense.core.db import DatabaseManager
            from shellsense.services.vault_service import VaultService
            stored = DatabaseManager.get_instance().get_vault_passwords()
            rows = [r for r in stored if VaultService.is_encrypted(r["encrypted_value"])]
            self._fill_snippets([r for r in stored if not VaultService.is_encrypted(r["encrypted_value"])])
            self.vault_table.setRowCount(0)
            if not rows:
                self._sync_empty_state(self.vault_table)
                return

            for row_idx, item in enumerate(rows):
                self.vault_table.insertRow(row_idx)
                key_name = item.get("key_name", "")
                enc_val = item.get("encrypted_value", "")
                updated_at = self._format_updated(item.get("updated_at", ""))

                item_key = QTableWidgetItem(key_name)
                item_key.setData(Qt.ItemDataRole.UserRole, {"key_name": key_name, "encrypted_value": enc_val})
                item_key.setForeground(QColor("#f8fafc"))

                item_status = QTableWidgetItem("Locked")
                item_status.setData(Qt.ItemDataRole.UserRole, {"key_name": key_name, "encrypted_value": enc_val})
                item_status.setForeground(QColor("#93c5fd"))

                item_date = QTableWidgetItem(updated_at)
                item_date.setData(Qt.ItemDataRole.UserRole, {"key_name": key_name, "encrypted_value": enc_val})
                item_date.setForeground(QColor("#94a3b8"))

                self.vault_table.setItem(row_idx, 0, item_key)
                self.vault_table.setItem(row_idx, 1, item_status)
                self.vault_table.setItem(row_idx, 2, item_date)
            self._on_filter_changed(self.search_filter.text())
            self._sync_empty_state(self.vault_table)
        except Exception as e:
            logger.error(f"Error refreshing vault table: {e}")

    def _fill_snippets(self, rows: list[dict]):
        table = self.snippets_table
        table.setRowCount(len(rows))
        for row_idx, item in enumerate(rows):
            data = {"key_name": item["key_name"], "encrypted_value": item["encrypted_value"]}
            one_line = " ".join(item["encrypted_value"].split())
            cells = ((item["key_name"], "#f8fafc"), (one_line[:200], "#e2e8f0"),
                     (self._format_updated(item.get("updated_at", "")), "#94a3b8"))
            for col, (text, color) in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.ItemDataRole.UserRole, data)
                cell.setForeground(QColor(color))
                table.setItem(row_idx, col, cell)
        self._on_filter_changed(self.search_filter.text())
        self._sync_empty_state(table)

    def refresh_shortcuts(self):
        try:
            from shellsense.core.db import DatabaseManager
            db = DatabaseManager.get_instance()
            rows = db.get_file_shortcuts()
            self.shortcuts_table.setRowCount(0)
            if not rows:
                self._sync_empty_state(self.shortcuts_table)
                return

            for row_idx, item in enumerate(rows):
                self.shortcuts_table.insertRow(row_idx)
                sc_name = item.get("shortcut_name", "")
                file_path = item.get("file_path", "")
                updated_at = self._format_updated(item.get("updated_at", ""))

                item_name = QTableWidgetItem(sc_name)
                item_name.setData(Qt.ItemDataRole.UserRole, {"shortcut_name": sc_name, "file_path": file_path})
                item_name.setForeground(QColor("#f8fafc"))

                item_path = QTableWidgetItem(file_path)
                item_path.setData(Qt.ItemDataRole.UserRole, {"shortcut_name": sc_name, "file_path": file_path})
                item_path.setForeground(QColor("#94a3b8"))

                item_date = QTableWidgetItem(updated_at)
                item_date.setData(Qt.ItemDataRole.UserRole, {"shortcut_name": sc_name, "file_path": file_path})
                item_date.setForeground(QColor("#94a3b8"))

                self.shortcuts_table.setItem(row_idx, 0, item_name)
                self.shortcuts_table.setItem(row_idx, 1, item_path)
                self.shortcuts_table.setItem(row_idx, 2, item_date)
            self._on_filter_changed(self.search_filter.text())
            self._sync_empty_state(self.shortcuts_table)
        except Exception as e:
            logger.error(f"Error refreshing shortcuts table: {e}")

    def refresh_commands(self):
        try:
            from shellsense.core.db import DatabaseManager
            db = DatabaseManager.get_instance()
            rows = db.get_terminal_commands()
            self.commands_table.setRowCount(0)
            if not rows:
                self._sync_empty_state(self.commands_table)
                return

            for row_idx, item in enumerate(rows):
                self.commands_table.insertRow(row_idx)
                cmd_name = item.get("command_name", "")
                cmd_str = item.get("command_string", "")
                updated_at = self._format_updated(item.get("updated_at", ""))

                item_name = QTableWidgetItem(cmd_name)
                item_name.setData(Qt.ItemDataRole.UserRole, {"command_name": cmd_name, "command_string": cmd_str})
                item_name.setForeground(QColor("#f8fafc"))

                item_cmd = QTableWidgetItem(cmd_str)
                item_cmd.setData(Qt.ItemDataRole.UserRole, {"command_name": cmd_name, "command_string": cmd_str})
                item_cmd.setForeground(QColor("#e2e8f0"))
                item_cmd.setFont(QFont("Consolas", 9))

                item_date = QTableWidgetItem(updated_at)
                item_date.setData(Qt.ItemDataRole.UserRole, {"command_name": cmd_name, "command_string": cmd_str})
                item_date.setForeground(QColor("#94a3b8"))

                self.commands_table.setItem(row_idx, 0, item_name)
                self.commands_table.setItem(row_idx, 1, item_cmd)
                self.commands_table.setItem(row_idx, 2, item_date)
            self._on_filter_changed(self.search_filter.text())
            self._sync_empty_state(self.commands_table)
        except Exception as e:
            logger.error(f"Error refreshing commands table: {e}")

    def _get_row_data(self, table: QTableWidget, item: QTableWidgetItem) -> dict:
        if not item:
            return {}
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            row = item.row()
            first = table.item(row, 0)
            data = first.data(Qt.ItemDataRole.UserRole) if first else {}
        return data or {}

    def _on_snippet_double_clicked(self, item: QTableWidgetItem):
        data = self._get_row_data(self.snippets_table, item)
        if data:
            QApplication.clipboard().setText(data["encrypted_value"])
            self._notify_parent(f"Copied '{data['key_name']}' to the clipboard.")

    def _on_snippet_context_menu(self, pos: QPoint):
        item = self.snippets_table.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())
        act_copy = menu.addAction("Copy text")
        act_edit = menu.addAction("Edit...")
        act_delete = menu.addAction("Delete")
        chosen = menu.exec(self.snippets_table.viewport().mapToGlobal(pos))
        if chosen == act_copy:
            self._on_snippet_double_clicked(item)
        elif chosen == act_edit:
            self._edit_snippet(item)
        elif chosen == act_delete:
            name = self._get_row_data(self.snippets_table, item)["key_name"]
            self._confirm_and_delete("vault", "Snippet", name, self.refresh_vault)

    def _on_vault_double_clicked(self, item: QTableWidgetItem):
        data = self._get_row_data(self.vault_table, item)
        key_name = data.get("key_name")
        enc_val = data.get("encrypted_value")
        if not key_name or not enc_val:
            return
        from shellsense.ui.dialogs import VaultPasswordDialog
        dialog = VaultPasswordDialog(key_name, enc_val, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.decrypted_text:
            cb = QApplication.clipboard()
            if cb:
                cb.setText(dialog.decrypted_text)
            # The entry stays encrypted; say what happened on the row itself.
            status = self.vault_table.item(item.row(), 1)
            if status:
                status.setText("Copied to clipboard")
            self._notify_parent(f"Copied '{key_name}' to the clipboard.")

    def _on_vault_context_menu(self, pos: QPoint):
        item = self.vault_table.itemAt(pos)
        data = self._get_row_data(self.vault_table, item)
        key_name = data.get("key_name")
        if not key_name:
            return
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())
        act_unlock = menu.addAction("🔓 Unlock & Copy Password")
        act_edit = menu.addAction("✏️ Edit Credential...")
        act_delete = menu.addAction("🗑️ Delete Credential")
        chosen = menu.exec(self.vault_table.viewport().mapToGlobal(pos))
        if chosen == act_unlock:
            self._on_vault_double_clicked(item)
        elif chosen == act_edit:
            from shellsense.ui.dialogs import VaultItemEditDialog
            dlg = VaultItemEditDialog(key_name=key_name, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_vault()
                self._notify_parent(f"🔒 Updated credential: {key_name}")
        elif chosen == act_delete:
            self._confirm_and_delete("vault", "Credential", key_name, self.refresh_vault)

    def _on_shortcut_double_clicked(self, item: QTableWidgetItem):
        data = self._get_row_data(self.shortcuts_table, item)
        file_path = data.get("file_path")
        sc_name = data.get("shortcut_name", "file")
        if not file_path:
            return
        import os
        try:
            if os.path.exists(file_path):
                os.startfile(file_path)
                self._notify_parent(f"📂 Opened file: {sc_name}")
            else:
                self._notify_parent(f"⚠️ Target file not found: {file_path}")
        except Exception as e:
            self._notify_parent(f"❌ Error opening file: {e}")

    def _on_shortcut_context_menu(self, pos: QPoint):
        item = self.shortcuts_table.itemAt(pos)
        data = self._get_row_data(self.shortcuts_table, item)
        file_path = data.get("file_path")
        sc_name = data.get("shortcut_name")
        if not file_path:
            return
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())
        act_open = menu.addAction("📂 Open File / Folder")
        act_copy = menu.addAction("📋 Copy Path to Clipboard")
        act_edit = menu.addAction("✏️ Edit Shortcut...")
        act_delete = menu.addAction("🗑️ Delete Shortcut")
        chosen = menu.exec(self.shortcuts_table.viewport().mapToGlobal(pos))
        if chosen == act_open:
            self._on_shortcut_double_clicked(item)
        elif chosen == act_copy:
            QApplication.clipboard().setText(file_path)
            self._notify_parent(f"📋 Copied path for '{sc_name}'")
        elif chosen == act_edit:
            from shellsense.ui.dialogs import ShortcutItemEditDialog
            dlg = ShortcutItemEditDialog(shortcut_name=sc_name, file_path=file_path, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_shortcuts()
                self._notify_parent(f"📁 Updated shortcut: {sc_name}")
        elif chosen == act_delete:
            self._confirm_and_delete("file", "File Shortcut", sc_name, self.refresh_shortcuts)

    def _load_preferred_shell(self) -> str:
        from shellsense.core.preferences import get_pref
        return get_pref("preferred_shell", DEFAULT_SHELL)

    def _save_preferred_shell(self, shell_label: str):
        from shellsense.core.preferences import set_pref
        set_pref("preferred_shell", shell_label)

    def _on_shell_changed(self, shell_text: str):
        self._save_preferred_shell(shell_text)

    def _build_shell_command(self, cmd_str: str) -> list[str]:
        shell_choice = (
            self.shell_combo.currentText()
            if hasattr(self, "shell_combo")
            else self._load_preferred_shell()
        )
        return build_shell_command(cmd_str, shell_choice)

    def _on_command_double_clicked(self, item: QTableWidgetItem):
        data = self._get_row_data(self.commands_table, item)
        cmd_str = data.get("command_string")
        if not cmd_str:
            return
        QApplication.clipboard().setText(cmd_str)
        import subprocess
        try:
            subprocess.Popen(self._build_shell_command(cmd_str), shell=False)
            self._notify_parent(f"⚡ Executed: {cmd_str}")
        except Exception as e:
            logger.error(f"Command execution error: {e}")
            self._notify_parent(f"❌ Execution error: {e}")

    def _on_command_context_menu(self, pos: QPoint):
        item = self.commands_table.itemAt(pos)
        data = self._get_row_data(self.commands_table, item)
        cmd_str = data.get("command_string")
        cmd_name = data.get("command_name")
        if not cmd_str:
            return
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())
        act_run = menu.addAction("⚡ Run Command")
        act_copy = menu.addAction("📋 Copy Command to Clipboard")
        act_edit = menu.addAction("✏️ Edit Command...")
        act_delete = menu.addAction("🗑️ Delete Command")
        chosen = menu.exec(self.commands_table.viewport().mapToGlobal(pos))
        if chosen == act_run:
            self._on_command_double_clicked(item)
        elif chosen == act_copy:
            QApplication.clipboard().setText(cmd_str)
            self._notify_parent(f"📋 Copied command '{cmd_name}'")
        elif chosen == act_edit:
            from shellsense.ui.dialogs import CommandItemEditDialog
            dlg = CommandItemEditDialog(command_name=cmd_name, command_string=cmd_str, is_edit=True, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.refresh_commands()
                self._notify_parent(f"⚡ Updated command: {cmd_name}")
        elif chosen == act_delete:
            self._confirm_and_delete("command", "Terminal Command", cmd_name, self.refresh_commands)

    # --- Windows Registry & Portability Methods ---

    def _toggle_startup(self, enabled: bool):
        from shellsense.core import startup
        try:
            startup.set_enabled(enabled)
            self._notify_parent("ShellSense will start with Windows." if enabled
                                else "ShellSense will no longer start with Windows.")
        except OSError as e:
            logger.error(f"Failed to toggle startup: {e}")
            self._notify_parent("Windows did not allow this change.")

    def _on_hotkey_changed(self, name: str):
        from shellsense.core.preferences import set_pref
        set_pref("hotkey", name)
        self.hotkey_changed.emit(name)

    def _export_backup(self):
        f, _ = QFileDialog.getSaveFileName(self, "Export ShellSense Backup", "shellsense_backup.json", "JSON Files (*.json)")
        if not f:
            return
        import json
        from shellsense.core.db import DatabaseManager
        db = DatabaseManager.get_instance()
        payload = {
            "version": "1.0",
            "vault_passwords": db.get_vault_passwords(),
            "file_shortcuts": db.get_file_shortcuts(),
            "terminal_commands": db.get_terminal_commands()
        }
        try:
            with open(f, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, indent=4)
            self._notify_parent(f"💾 Backup successfully exported to {os.path.basename(f)}!")
        except Exception as e:
            self._notify_parent(f"❌ Error exporting backup: {e}")

    def _import_backup(self):
        f, _ = QFileDialog.getOpenFileName(self, "Import ShellSense Backup", "", "JSON Files (*.json)")
        if not f:
            return
        import json
        from shellsense.core.db import DatabaseManager
        db = DatabaseManager.get_instance()
        try:
            with open(f, "r", encoding="utf-8") as fp:
                payload = json.load(fp)
            
            imported_count = 0
            for item in payload.get("vault_passwords", []):
                k = item.get("key_name")
                v = item.get("encrypted_value")
                if k and v:
                    db.save_entry("vault", k, v)
                    imported_count += 1

            for item in payload.get("file_shortcuts", []):
                k = item.get("shortcut_name")
                v = item.get("file_path")
                if k and v:
                    db.save_entry("file", k, v)
                    imported_count += 1

            for item in payload.get("terminal_commands", []):
                k = item.get("command_name")
                v = item.get("command_string")
                if k and v:
                    db.save_entry("command", k, v)
                    imported_count += 1

            self.refresh_all()
            self._notify_parent(f"📥 Successfully imported {imported_count} records from backup!")
        except Exception as e:
            self._notify_parent(f"❌ Error importing backup: {e}")

    def _notify_parent(self, text: str):
        parent = self.parent()
        while parent:
            if hasattr(parent, 'show_result_message'):
                parent.show_result_message(text, show_actions=True, auto_hide=False)
                return
            parent = parent.parent()
        # The Hub window has no result area; use the hint line.
        self.hint_label.setText(text)

    def _menu_stylesheet(self) -> str:
        return """
            QMenu {
                background-color: rgba(18, 20, 28, 0.98);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 8px;
                padding: 4px;
            }
            QMenu::item {
                background-color: transparent;
                padding: 6px 18px;
                color: #e2e8f0;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif;
                font-size: 12px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: rgba(59, 130, 246, 0.35);
                color: #ffffff;
            }
        """


