import threading
from typing import Optional
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QFrame, QLabel, QLineEdit, QHBoxLayout, 
    QPushButton, QApplication, QFileDialog, QComboBox, QCheckBox, QPlainTextEdit
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QEvent
from shellsense.services import records
from shellsense.services.vault_service import VaultService
from shellsense.core.logger import logger

_ACTIVE_AI_THREADS: set[QThread] = set()

def center_widget_on_screen(widget):
    """Centers any top-level dialog on the primary desktop screen geometry."""
    screen = QApplication.primaryScreen()
    if screen:
        geom = screen.availableGeometry()
        x = (geom.width() - widget.width()) // 2
        y = (geom.height() - widget.height()) // 2
        widget.move(x, y)

class SaveRecordMixin:
    """Shared by the add/edit dialogs: nothing saved is ever replaced without a second press.

    Needs self.error_lbl and self.save_btn, and calls _watch_name once with the name field.
    """

    def _watch_name(self, field: QLineEdit):
        self._warned = set()
        self._save_label = self.save_btn.text()
        field.textChanged.connect(self._forget_warnings)

    def _forget_warnings(self):
        self._warned.clear()
        self.save_btn.setText(self._save_label)
        self.error_lbl.hide()

    def _warn_once(self, warning: str, button: str) -> bool:
        """Show the warning; True once the user pressed the button again for the same name."""
        if warning in self._warned:
            return True
        self._warned.add(warning)
        self.save_btn.setText(button)
        self._show_error(warning)
        return False

    def _show_error(self, text: str):
        self.error_lbl.setText(text)
        self.error_lbl.show()

    def _store(self, kind: str, name: str, value: str, original: str = "") -> bool:
        """Save the record, after a warning if the name is taken. False leaves the dialog open."""
        existing = records.find_existing(kind, name, ignore=original)
        if existing:
            saved, is_password = existing
            if kind == records.SNIPPET and is_password:
                self._show_error(f"A password is already called “{saved}”. Choose another name.")
                return False
            if not self._warn_once(f"“{saved}” already exists. Press Replace to overwrite it.", "Replace"):
                return False
        if not records.save_record(kind, name, value, replaces=(original, existing[0] if existing else "")):
            self._show_error("Could not save. Try again.")
            return False
        self.saved_name = name
        return True


class VaultPasswordDialog(QDialog):
    def __init__(self, key_name: str, enc_val: str, parent=None):
        super().__init__(parent)
        self.key_name = key_name
        self.enc_val = enc_val
        self.decrypted_text = None
        
        self.setWindowTitle("ShellSense Vault - Password / PIN Required")
        self.setFixedSize(380, 180)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.initUI()
        self.center_on_screen()

    def center_on_screen(self):
        center_widget_on_screen(self)

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        
        frame = QFrame(self)
        frame.setStyleSheet("""
            QFrame {
                background-color: #121826;
                border: 1px solid #3b82f6;
                border-radius: 12px;
            }
        """)
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(16, 16, 16, 16)
        frame_layout.setSpacing(10)

        title_lbl = QLabel(f"🔒 <b>Protected Snippet:</b> {self.key_name}", frame)
        title_lbl.setStyleSheet("color: #93c5fd; font-size: 14px; border: none;")
        frame_layout.addWidget(title_lbl)

        self.pass_input = QLineEdit(frame)
        self.pass_input.setPlaceholderText("Enter Master Password or PIN...")
        self.pass_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pass_input.setStyleSheet("""
            QLineEdit {
                background: #1a1d27;
                color: #ffffff;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 8px 12px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border: 1px solid #3b82f6;
            }
        """)
        self.pass_input.returnPressed.connect(self.attempt_unlock)
        frame_layout.addWidget(self.pass_input)

        self.error_lbl = QLabel("", frame)
        self.error_lbl.setStyleSheet("color: #ef4444; font-size: 11px; border: none;")
        self.error_lbl.hide()
        frame_layout.addWidget(self.error_lbl)

        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)
        
        cancel_btn = QPushButton("Cancel", frame)
        cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 6px 14px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #475569;
            }
        """)
        cancel_btn.clicked.connect(self.reject)
        
        unlock_btn = QPushButton("Unlock & Copy", frame)
        unlock_btn.setStyleSheet("""
            QPushButton {
                background: #2563eb;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 6px 14px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: #1d4ed8;
            }
        """)
        unlock_btn.clicked.connect(self.attempt_unlock)
        # Enter belongs to the password field only; otherwise QDialog also
        # "clicks" Cancel, closing the dialog before a wrong-password error is seen.
        cancel_btn.setAutoDefault(False)
        unlock_btn.setAutoDefault(False)

        btn_box.addStretch()
        btn_box.addWidget(cancel_btn)
        btn_box.addWidget(unlock_btn)
        frame_layout.addLayout(btn_box)

        layout.addWidget(frame)

    def showEvent(self, event):
        super().showEvent(event)
        self.center_on_screen()
        if hasattr(self, 'pass_input'):
            self.pass_input.setFocus()

    def attempt_unlock(self):
        password = self.pass_input.text()
        if not password:
            self.error_lbl.setText("Password or PIN cannot be empty.")
            self.error_lbl.show()
            return
            
        decrypted = VaultService.decrypt_value(self.enc_val, password)
        if decrypted is not None:
            self.decrypted_text = decrypted
            self.accept()
        else:
            self.error_lbl.setText("Incorrect master password or PIN.")
            self.error_lbl.show()
            self.pass_input.selectAll()

class DestructiveConfirmDialog(QDialog):
    """Confirmation modal for safety-critical and destructive operations (POWER_OFF, RESTART, PROCESS_KILL)."""
    def __init__(self, action_title: str, action_desc: str, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.action_title = action_title
        self.action_desc = action_desc
        self.initUI()

    def center_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen:
            screen_geometry = screen.availableGeometry()
            x = (screen_geometry.width() - self.width()) // 2
            y = (screen_geometry.height() - self.height()) // 2
            self.move(x, y)

    def initUI(self):
        self.setFixedSize(420, 210)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)

        frame = QFrame(self)
        frame.setStyleSheet("""
            QFrame {
                background: #0f172a;
                border: 2px solid #ef4444;
                border-radius: 12px;
            }
        """)
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(22, 18, 22, 18)
        frame_layout.setSpacing(12)

        header = QLabel("⚠️ Confirm System Action", frame)
        header.setStyleSheet("color: #ef4444; font-size: 15px; font-weight: bold; border: none;")
        frame_layout.addWidget(header)

        desc = QLabel(frame)
        desc.setTextFormat(Qt.TextFormat.RichText)
        desc.setText(f"Are you sure you want to execute:<br><b style='color: #f8fafc; font-size: 14px;'>{self.action_desc}</b>?")
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #e2e8f0; font-size: 13px; border: none; line-height: 1.4;")
        frame_layout.addWidget(desc)

        btn_box = QHBoxLayout()
        btn_box.setSpacing(10)

        self.cancel_btn = QPushButton("Cancel (Esc)", frame)
        self.cancel_btn.setMinimumWidth(120)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #475569;
            }
            QPushButton:focus {
                border: 2px solid #93c5fd;
                outline: none;
            }
        """)
        self.cancel_btn.setDefault(True)
        self.cancel_btn.setAutoDefault(True)
        self.cancel_btn.clicked.connect(self.reject)

        self.confirm_btn = QPushButton("Yes, Execute", frame)
        self.confirm_btn.setStyleSheet("""
            QPushButton {
                background: #dc2626;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: #b91c1c;
            }
        """)
        self.confirm_btn.setDefault(False)
        self.confirm_btn.setAutoDefault(False)
        self.confirm_btn.installEventFilter(self)
        self.confirm_btn.clicked.connect(self.accept)
        btn_box.addStretch()
        btn_box.addWidget(self.cancel_btn)
        btn_box.addWidget(self.confirm_btn)
        frame_layout.addLayout(btn_box)

        layout.addWidget(frame)
        self.center_on_screen()
        self.cancel_btn.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self.center_on_screen()
        if hasattr(self, "cancel_btn"):
            self.cancel_btn.setFocus()

    def eventFilter(self, watched, event):
        if watched is getattr(self, "confirm_btn", None) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.reject()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.reject()
            return
        super().keyPressEvent(event)

class WelcomeDialog(QDialog):
    """Shown once on a new install. Asks for nothing; closing it any way is fine."""
    # 'Try it now' opens the bar with the first one typed.
    EXAMPLES = (("18% gst on 2499", "calculate"), ("10:30 am est to ist", "convert time zones, units or money"),
                ("timer 25 min study", "set a timer"), ("open downloads", "open a folder or app"))

    def __init__(self, hotkey: str, hotkey_ok: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to ShellSense")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        container = QFrame(self)
        container.setObjectName("Container")
        container.setFixedWidth(420)
        container.setStyleSheet("""
            QFrame#Container {
                background: #0f1118;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 12px;
            }
            QLabel, QCheckBox {
                color: #e2e8f0;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif;
                font-size: 13px;
                background: transparent;
            }
            QPushButton {
                background-color: #2563eb;
                border: 1px solid #3b82f6;
                border-radius: 7px;
                color: #ffffff;
                font-size: 13px;
                font-weight: 600;
                padding: 9px;
            }
            QPushButton:hover, QPushButton:focus { background-color: #1d4ed8; border-color: #93c5fd; }
        """)
        inner = QVBoxLayout(container)
        inner.setContentsMargins(24, 22, 24, 22)
        inner.setSpacing(12)

        title = QLabel("ShellSense is ready", container)
        title.setStyleSheet("font-size: 18px; font-weight: 600; color: #f8fafc;")
        inner.addWidget(title)

        if hotkey_ok:
            how = f"Press <b>{hotkey}</b> in any app, type, then press Enter."
        else:
            how = (f"Another app already uses {hotkey}. Click the ShellSense icon near the clock to open it, "
                   "or type <b>settings</b> to pick a different shortcut.")
        self.how_label = QLabel(how, container)
        self.how_label.setWordWrap(True)
        inner.addWidget(self.how_label)

        examples = QLabel(
            "<table cellspacing='0' cellpadding='4'>"
            + "".join(f"<tr><td><code>{example}</code></td><td style='color:#94a3b8'>{what}</td></tr>"
                      for example, what in self.EXAMPLES)
            + "</table>", container)
        inner.addWidget(examples)

        pin_tip = QLabel("For one-click access: open Start, right-click <b>ShellSense</b>, choose "
                         "<b>Pin to taskbar</b>. On Windows 11 it may be under <b>More</b>.", container)
        pin_tip.setWordWrap(True)
        inner.addWidget(pin_tip)

        self.startup_checkbox = QCheckBox("Start ShellSense with Windows", container)
        from shellsense.core import startup
        self.startup_checkbox.setChecked(startup.is_enabled())
        self.startup_checkbox.toggled.connect(self._toggle_startup)
        inner.addWidget(self.startup_checkbox)

        privacy = QLabel("No account needed. Your data stays on this PC. "
                         "Currency rates and translations use the internet.", container)
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color: #94a3b8; font-size: 12px;")
        inner.addWidget(privacy)

        try_btn = QPushButton("Try it now", container)
        try_btn.setDefault(True)
        try_btn.clicked.connect(self.accept)
        inner.addWidget(try_btn)
        try_btn.setFocus()

        layout.addWidget(container)
        self.adjustSize()
        center_widget_on_screen(self)

    def _toggle_startup(self, enabled: bool):
        from shellsense.core import startup
        try:
            startup.set_enabled(enabled)
        except OSError as e:
            logger.error(f"Failed to toggle startup: {e}")
            self.startup_checkbox.setText("Start ShellSense with Windows (Windows did not allow this)")


class ConfirmDeleteDialog(QDialog):
    def __init__(self, category_label: str, item_name: str, parent=None):
        super().__init__(parent)
        self.category_label = category_label
        self.item_name = item_name
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(380, 160)
        self.initUI()
        self.center_on_screen()

    def center_on_screen(self):
        center_widget_on_screen(self)

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        container = QFrame(self)
        container.setStyleSheet("""
            QFrame {
                background-color: #0f172a;
                border: 1px solid rgba(239, 68, 68, 0.6);
                border-radius: 12px;
            }
        """)
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(18, 16, 18, 16)
        c_layout.setSpacing(12)
        
        title = QLabel(f"🗑️ Delete {self.category_label}?", container)
        title.setStyleSheet("color: #ef4444; font-size: 14px; font-weight: bold; border: none;")
        c_layout.addWidget(title)
        
        msg = QLabel(f"Are you sure you want to delete <b>{self.item_name}</b>? This action cannot be undone.", container)
        msg.setWordWrap(True)
        msg.setStyleSheet("color: #e2e8f0; font-size: 12px; border: none;")
        c_layout.addWidget(msg)
        
        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)
        
        cancel_btn = QPushButton("Cancel", container)
        cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 6px 14px;
                font-weight: 500;
            }
            QPushButton:hover { background: #475569; }
        """)
        cancel_btn.clicked.connect(self.reject)
        
        del_btn = QPushButton("Delete", container)
        del_btn.setStyleSheet("""
            QPushButton {
                background: #dc2626;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 6px 14px;
                font-weight: bold;
            }
            QPushButton:hover { background: #b91c1c; }
        """)
        del_btn.clicked.connect(self.accept)
        
        btn_box.addStretch()
        btn_box.addWidget(cancel_btn)
        btn_box.addWidget(del_btn)
        c_layout.addLayout(btn_box)
        
        layout.addWidget(container)

    def showEvent(self, event):
        super().showEvent(event)
        self.center_on_screen()


class SnippetItemEditDialog(SaveRecordMixin, QDialog):
    """Plain text the user copies often. Not encrypted, so it says so for names that look secret."""

    def __init__(self, name: str = "", value: str = "", is_edit: bool = False, parent=None):
        super().__init__(parent)
        self.orig_name = name if is_edit else ""
        self.saved_name = ""
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(440, 330)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        container = QFrame(self)
        container.setObjectName("Container")
        container.setStyleSheet("""
            QFrame#Container {
                background: #0f172a;
                border: 1px solid rgba(59, 130, 246, 0.6);
                border-radius: 12px;
            }
            QLabel { color: #94a3b8; font-size: 12px; font-weight: 600; }
            QLineEdit, QPlainTextEdit {
                background: #1a1d27;
                color: #ffffff;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 7px 10px;
                font-size: 13px;
            }
            QLineEdit:focus, QPlainTextEdit:focus { border-color: #3b82f6; }
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 500;
            }
            QPushButton:hover { background: #475569; }
            QPushButton#Save { background: #2563eb; color: #ffffff; font-weight: bold; }
            QPushButton#Save:hover { background: #1d4ed8; }
            QPushButton:focus { border-color: #93c5fd; }
        """)
        inner = QVBoxLayout(container)
        inner.setContentsMargins(20, 18, 20, 18)
        inner.setSpacing(8)

        title = QLabel("Edit snippet" if is_edit else "Save a snippet", container)
        title.setStyleSheet("color: #93c5fd; font-size: 15px; font-weight: bold;")
        inner.addWidget(title)

        name_label = QLabel("Name", container)
        self.name_input = QLineEdit(name, container)
        self.name_input.setPlaceholderText("email")
        name_label.setBuddy(self.name_input)
        inner.addWidget(name_label)
        inner.addWidget(self.name_input)

        value_label = QLabel("Text", container)
        self.value_input = QPlainTextEdit(value, container)
        self.value_input.setPlaceholderText("me@example.com")
        self.value_input.setTabChangesFocus(True)
        value_label.setBuddy(self.value_input)
        inner.addWidget(value_label)
        inner.addWidget(self.value_input, stretch=1)

        self.error_lbl = QLabel("", container)
        self.error_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setStyleSheet("color: #fbbf24; font-size: 12px; font-weight: normal;")
        self.error_lbl.hide()
        inner.addWidget(self.error_lbl)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        cancel_btn = QPushButton("Cancel", container)
        cancel_btn.setAutoDefault(False)
        cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save", container)
        self.save_btn.setObjectName("Save")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        buttons.addStretch()
        buttons.addWidget(cancel_btn)
        buttons.addWidget(self.save_btn)
        inner.addLayout(buttons)
        layout.addWidget(container)
        self._watch_name(self.name_input)

        # First empty field; when both came from the bar, Enter confirms what is shown.
        if not name:
            self.name_input.setFocus()
        elif not value:
            self.value_input.setFocus()
        else:
            self.save_btn.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        center_widget_on_screen(self)

    def save(self):
        name = self.name_input.text().strip()
        value = self.value_input.toPlainText().strip()
        if not name or not value:
            self._show_error("Type a name." if not name else "Type the text to save.")
            (self.value_input if name else self.name_input).setFocus()
            return
        if len(value) > records.MAX_SNIPPET_CHARS:
            self._show_error(f"This text is too long. The limit is {records.MAX_SNIPPET_CHARS:,} characters.")
            return
        if VaultService.is_encrypted(value):
            self._show_error("Text that starts with “ENC:” cannot be saved as a snippet.")
            return
        if records.looks_secret(name) and name != self.orig_name and not self._warn_once(
                "This looks like a password, and snippets are not encrypted. "
                "Type add password in the bar to encrypt it, or press Save anyway.", "Save anyway"):
            return
        if self._store(records.SNIPPET, name, value, self.orig_name):
            self.accept()


class VaultItemEditDialog(SaveRecordMixin, QDialog):
    def __init__(self, key_name: str = "", is_edit: bool = False, parent=None, secret_value: str = ""):
        super().__init__(parent)
        self.is_edit = is_edit
        self.orig_key_name = key_name
        self.key_name = key_name
        self.secret_value = secret_value
        self.encrypted_value = ""
        
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(420, 430)
        self.initUI()
        self.center_on_screen()

    def center_on_screen(self):
        center_widget_on_screen(self)

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        container = QFrame(self)
        container.setStyleSheet("""
            QFrame {
                background: #0f172a;
                border: 1px solid rgba(59, 130, 246, 0.6);
                border-radius: 12px;
            }
            QLabel {
                color: #94a3b8;
                font-size: 11px;
                font-weight: 600;
                border: none;
            }
            QLineEdit {
                background: #1a1d27;
                color: #ffffff;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 7px 10px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border-color: #3b82f6;
            }
        """)
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(20, 18, 20, 18)
        c_layout.setSpacing(10)
        
        title_text = "🔒 Edit Credential" if self.is_edit else "🔒 Add New Vault Credential"
        title = QLabel(title_text, container)
        title.setStyleSheet("color: #93c5fd; font-size: 15px; font-weight: bold; border: none;")
        c_layout.addWidget(title)
        
        c_layout.addWidget(QLabel("CREDENTIAL / KEY NAME", container))
        self.key_input = QLineEdit(container)
        self.key_input.setPlaceholderText("e.g. github_token, wifi_password")
        self.key_input.setText(self.key_name)
        c_layout.addWidget(self.key_input)
        
        c_layout.addWidget(QLabel("SECRET VALUE TO PROTECT", container))
        self.val_input = QLineEdit(container)
        self.val_input.setPlaceholderText("Enter the password or secret...")
        self.val_input.setEchoMode(QLineEdit.EchoMode.Password)
        if self.secret_value:
            self.val_input.setText(self.secret_value)
        c_layout.addWidget(self.val_input)
        
        c_layout.addWidget(QLabel("MASTER PASSWORD / PIN (USED TO ENCRYPT)", container))
        self.pwd_input = QLineEdit(container)
        self.pwd_input.setPlaceholderText("Enter your master password or PIN...")
        self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        c_layout.addWidget(self.pwd_input)

        c_layout.addWidget(QLabel("CONFIRM MASTER PASSWORD / PIN", container))
        self.confirm_pwd_input = QLineEdit(container)
        self.confirm_pwd_input.setPlaceholderText("Re-enter your master password or PIN...")
        self.confirm_pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pwd_input.returnPressed.connect(self.confirm_pwd_input.setFocus)
        self.confirm_pwd_input.returnPressed.connect(self.save)
        c_layout.addWidget(self.confirm_pwd_input)

        show_box = QCheckBox("Show secret and passwords", container)
        show_box.setStyleSheet("QCheckBox { color: #94a3b8; font-size: 11px; border: none; }")
        show_box.toggled.connect(self._set_secrets_visible)
        c_layout.addWidget(show_box)
        
        self.error_lbl = QLabel("", container)
        self.error_lbl.setStyleSheet("color: #ef4444; font-size: 11px; border: none;")
        self.error_lbl.hide()
        c_layout.addWidget(self.error_lbl)
        
        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)
        
        cancel_btn = QPushButton("Cancel", container)
        cancel_btn.setAutoDefault(False)
        cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 500;
            }
            QPushButton:hover { background: #475569; }
        """)
        cancel_btn.clicked.connect(self.reject)
        
        save_btn = self.save_btn = QPushButton("Save Credential", container)
        save_btn.setAutoDefault(False)
        save_btn.setStyleSheet("""
            QPushButton {
                background: #2563eb;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: bold;
            }
            QPushButton:hover { background: #1d4ed8; }
        """)
        save_btn.clicked.connect(self.save)
        
        btn_box.addStretch()
        btn_box.addWidget(cancel_btn)
        btn_box.addWidget(save_btn)
        c_layout.addLayout(btn_box)
        
        layout.addWidget(container)
        self._watch_name(self.key_input)

    def _set_secrets_visible(self, visible: bool):
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        for field in (self.val_input, self.pwd_input, self.confirm_pwd_input):
            field.setEchoMode(mode)

    def showEvent(self, event):
        super().showEvent(event)
        self.center_on_screen()
        if hasattr(self, 'key_input'):
            if not self.key_input.text():
                self.key_input.setFocus()
            elif hasattr(self, 'val_input') and not self.val_input.text():
                self.val_input.setFocus()
            elif hasattr(self, 'pwd_input'):
                self.pwd_input.setFocus()

    def save(self):
        k = self.key_input.text().strip()
        v = self.val_input.text()
        pwd = self.pwd_input.text()
        confirm_pwd = self.confirm_pwd_input.text()
        if not k:
            self.error_lbl.setText("Credential name cannot be empty.")
            self.error_lbl.show()
            return
        if not v:
            self.error_lbl.setText("Secret value cannot be empty.")
            self.error_lbl.show()
            return
        if not pwd:
            self.error_lbl.setText("Master password is required for encryption.")
            self.error_lbl.show()
            return
        if pwd != confirm_pwd:
            self.error_lbl.setText("Master passwords do not match.")
            self.error_lbl.show()
            self.confirm_pwd_input.selectAll()
            self.confirm_pwd_input.setFocus()
            return
            
        enc_val = VaultService.encrypt_value(v, pwd)
        if not enc_val or not VaultService.is_encrypted(enc_val):
            self.error_lbl.setText("Failed to encrypt secret value.")
            self.error_lbl.show()
            return
        self.key_name = k
        self.encrypted_value = enc_val
        if self._store(records.PASSWORD, k, enc_val, self.orig_key_name if self.is_edit else ""):
            self.accept()


class ShortcutItemEditDialog(SaveRecordMixin, QDialog):
    def __init__(self, shortcut_name: str = "", file_path: str = "", is_edit: bool = False, parent=None):
        super().__init__(parent)
        self.is_edit = is_edit
        self.orig_name = shortcut_name
        self.shortcut_name = shortcut_name
        self.file_path = file_path
        
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(460, 250)
        self.initUI()
        self.center_on_screen()

    def center_on_screen(self):
        center_widget_on_screen(self)

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        container = QFrame(self)
        container.setStyleSheet("""
            QFrame {
                background: #0f172a;
                border: 1px solid rgba(59, 130, 246, 0.6);
                border-radius: 12px;
            }
            QLabel {
                color: #94a3b8;
                font-size: 11px;
                font-weight: 600;
                border: none;
            }
            QLineEdit {
                background: #1a1d27;
                color: #ffffff;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 7px 10px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border-color: #3b82f6;
            }
        """)
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(20, 18, 20, 18)
        c_layout.setSpacing(10)
        
        title_text = "📁 Edit File Shortcut" if self.is_edit else "📁 Add New File Shortcut"
        title = QLabel(title_text, container)
        title.setStyleSheet("color: #93c5fd; font-size: 15px; font-weight: bold; border: none;")
        c_layout.addWidget(title)
        
        c_layout.addWidget(QLabel("SHORTCUT ALIAS", container))
        self.name_input = QLineEdit(container)
        self.name_input.setPlaceholderText("e.g. resume, budget, project_dir")
        self.name_input.setText(self.shortcut_name)
        c_layout.addWidget(self.name_input)
        
        c_layout.addWidget(QLabel("TARGET FILE OR FOLDER PATH", container))
        path_box = QHBoxLayout()
        path_box.setSpacing(8)
        self.path_input = QLineEdit(container)
        self.path_input.setPlaceholderText("C:\\path\\to\\file.pdf")
        self.path_input.setText(self.file_path)
        path_box.addWidget(self.path_input)
        
        browse_file_btn = QPushButton("📄 File...", container)
        browse_file_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 12px;
                font-size: 12px;
            }
            QPushButton:hover { background: #475569; }
        """)
        browse_file_btn.clicked.connect(self.browse_file)
        path_box.addWidget(browse_file_btn)
        
        browse_dir_btn = QPushButton("📁 Folder...", container)
        browse_dir_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 12px;
                font-size: 12px;
            }
            QPushButton:hover { background: #475569; }
        """)
        browse_dir_btn.clicked.connect(self.browse_dir)
        path_box.addWidget(browse_dir_btn)
        
        c_layout.addLayout(path_box)
        
        self.error_lbl = QLabel("", container)
        self.error_lbl.setStyleSheet("color: #ef4444; font-size: 11px; border: none;")
        self.error_lbl.hide()
        c_layout.addWidget(self.error_lbl)
        
        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)
        
        cancel_btn = QPushButton("Cancel", container)
        cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 500;
            }
            QPushButton:hover { background: #475569; }
        """)
        cancel_btn.clicked.connect(self.reject)
        
        save_btn = self.save_btn = QPushButton("Save Shortcut", container)
        save_btn.setStyleSheet("""
            QPushButton {
                background: #2563eb;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: bold;
            }
            QPushButton:hover { background: #1d4ed8; }
        """)
        save_btn.clicked.connect(self.save)
        
        btn_box.addStretch()
        btn_box.addWidget(cancel_btn)
        btn_box.addWidget(save_btn)
        c_layout.addLayout(btn_box)
        
        layout.addWidget(container)

        # Enter saves; without this it presses the first button, which opens the file picker again.
        for btn in (browse_file_btn, browse_dir_btn, cancel_btn):
            btn.setAutoDefault(False)
        save_btn.setDefault(True)
        self._watch_name(self.name_input)

    def browse_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Select Shortcut File")
        if f:
            self.path_input.setText(f)

    def browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Select Shortcut Directory")
        if d:
            self.path_input.setText(d)

    def save(self):
        k = self.name_input.text().strip()
        v = self.path_input.text().strip()
        if not k:
            self.error_lbl.setText("Shortcut name cannot be empty.")
            self.error_lbl.show()
            return
        if not v:
            self.browse_file()  # Enter after the name goes straight to picking the file
            v = self.path_input.text().strip()
        if not v:
            self.error_lbl.setText("Target file/folder path cannot be empty.")
            self.error_lbl.show()
            return
            
        if self._store(records.FILE, k, v, self.orig_name if self.is_edit else ""):
            self.accept()


class CommandAIGeneratorThread(QThread):
    command_generated = pyqtSignal(str, str, str) # (query, syntax, source)

    def __init__(self, query: str, parent=None, request_id: int = 0):
        super().__init__(parent)
        self.query = query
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
        try:
            from shellsense.services.local_model_service import LocalModelService
            model_svc = LocalModelService.get_instance()
            if self.is_cancelled():
                return
            syntax = model_svc.generate_shell_syntax(self.query)
            if self.is_cancelled():
                return
            source = "AI Model" if not syntax.startswith("#") and ("Get-" in syntax or "Stop-" in syntax or "wsl" in syntax or "ipconfig" in syntax) else "Verified Template"
            self.command_generated.emit(self.query, syntax, source)
        except Exception as e:
            if not self.is_cancelled():
                logger.error(f"Command AI generator error: {e}")
                self.command_generated.emit(self.query, "", f"Error: {e}")


class CommandItemEditDialog(SaveRecordMixin, QDialog):
    def __init__(self, command_name: str = "", command_string: str = "", is_edit: bool = False, parent=None):
        super().__init__(parent)
        self.is_edit = is_edit
        self.orig_name = command_name
        self._last_generated_cmd = ""
        self._generator_thread = None
        self._request_id = 0
        
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(540, 420)
        self.center_on_screen()
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        container = QFrame(self)
        container.setStyleSheet("""
            QFrame {
                background: #0f172a;
                border: 1px solid rgba(59, 130, 246, 0.65);
                border-radius: 12px;
            }
            QLabel {
                color: #94a3b8;
                font-size: 11px;
                font-weight: 600;
                border: none;
            }
            QLineEdit {
                background: #1a1d27;
                color: #ffffff;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 7px 10px;
                font-size: 13px;
                font-family: 'Consolas', 'Cascadia Code', monospace;
            }
            QLineEdit:focus {
                border-color: #3b82f6;
            }
        """)
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(22, 20, 22, 20)
        c_layout.setSpacing(10)
        
        # 1. Header
        title_text = "⚡ Edit Terminal Command" if is_edit else "⚡ Add New Terminal Command"
        title = QLabel(title_text, container)
        title.setStyleSheet("color: #93c5fd; font-size: 15px; font-weight: bold; border: none;")
        c_layout.addWidget(title)
        
        sub_title = QLabel("Type a command alias or natural language intent — ShellSense AI auto-generates the exact syntax.", container)
        sub_title.setWordWrap(True)
        sub_title.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: normal; border: none;")
        c_layout.addWidget(sub_title)
        
        # 2. Command Name / Intent Field with Auto-Generate Button
        name_hdr = QHBoxLayout()
        name_hdr.addWidget(QLabel("COMMAND ALIAS / WHAT YOU WANT TO DO", container))
        name_hdr.addStretch()
        
        self.ai_btn = QPushButton("✨ Auto-Generate with AI", container)
        self.ai_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(59, 130, 246, 0.2);
                border: 1px solid rgba(59, 130, 246, 0.5);
                border-radius: 5px;
                color: #93c5fd;
                font-size: 11px;
                font-weight: 600;
                padding: 3px 8px;
            }
            QPushButton:hover {
                background-color: rgba(59, 130, 246, 0.35);
                color: #ffffff;
            }
        """)
        self.ai_btn.clicked.connect(self._trigger_ai_generation)
        name_hdr.addWidget(self.ai_btn)
        c_layout.addLayout(name_hdr)
        
        self.name_input = QLineEdit(container)
        self.name_input.setPlaceholderText("e.g. restart wsl, kill node, flush dns, clean temp files, check ip")
        self.name_input.setText(command_name)
        self.name_input.textChanged.connect(self._on_name_text_changed)
        c_layout.addWidget(self.name_input)
        
        # 3. Layer of Confirmation & Preview Card
        self.preview_card = QFrame(container)
        self.preview_card.setStyleSheet("""
            QFrame {
                background-color: rgba(30, 41, 59, 0.7);
                border: 1px solid rgba(59, 130, 246, 0.35);
                border-radius: 8px;
            }
        """)
        preview_layout = QVBoxLayout(self.preview_card)
        preview_layout.setContentsMargins(12, 10, 12, 10)
        preview_layout.setSpacing(6)
        
        p_hdr = QHBoxLayout()
        p_title = QLabel("AI GENERATED SYNTAX PREVIEW", self.preview_card)
        p_title.setStyleSheet("color: #93c5fd; font-size: 10px; font-weight: bold; letter-spacing: 0.5px;")
        p_hdr.addWidget(p_title)
        p_hdr.addStretch()
        
        self.source_badge = QLabel("Verified Engine", self.preview_card)
        self.source_badge.setStyleSheet("color: #6ee7b7; font-size: 10px; font-weight: 600; padding: 2px 6px; background: rgba(16, 185, 129, 0.15); border-radius: 4px;")
        p_hdr.addWidget(self.source_badge)
        preview_layout.addLayout(p_hdr)
        
        self.preview_code_lbl = QLabel("Type a command above to see AI-generated syntax...", self.preview_card)
        self.preview_code_lbl.setWordWrap(True)
        self.preview_code_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_code_lbl.setStyleSheet("color: #f1f5f9; font-family: 'Consolas', 'Cascadia Code', monospace; font-size: 12px; background: rgba(18, 20, 28, 0.6); padding: 6px 8px; border-radius: 4px; border: 1px solid rgba(255, 255, 255, 0.05);")
        preview_layout.addWidget(self.preview_code_lbl)
        
        p_actions = QHBoxLayout()
        p_actions.addStretch()
        self.accept_preview_btn = QPushButton("✓ Use This Command", self.preview_card)
        self.accept_preview_btn.setStyleSheet("""
            QPushButton {
                background-color: #2563eb;
                color: #ffffff;
                border: none;
                border-radius: 5px;
                padding: 4px 12px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #1d4ed8; }
        """)
        self.accept_preview_btn.clicked.connect(self._accept_preview_syntax)
        p_actions.addWidget(self.accept_preview_btn)
        preview_layout.addLayout(p_actions)
        
        c_layout.addWidget(self.preview_card)
        if not command_string and not command_name:
            self.preview_card.hide()
        
        # 4. Final Shell Command Input
        c_layout.addWidget(QLabel("SHELL COMMAND / SCRIPT (POWERSHELL / CMD)", container))
        self.cmd_input = QLineEdit(container)
        self.cmd_input.setPlaceholderText("e.g. wsl --shutdown, Stop-Process -Name 'node' -Force, ipconfig /flushdns")
        self.cmd_input.setText(command_string)
        c_layout.addWidget(self.cmd_input)
        
        self.error_lbl = QLabel("", container)
        self.error_lbl.setStyleSheet("color: #ef4444; font-size: 11px; border: none;")
        self.error_lbl.hide()
        c_layout.addWidget(self.error_lbl)
        
        # 5. Dialog Buttons
        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)
        
        cancel_btn = QPushButton("Cancel", container)
        cancel_btn.setStyleSheet("""
            QPushButton {
                background: #334155;
                color: #e2e8f0;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-weight: 500;
            }
            QPushButton:hover { background: #475569; }
        """)
        cancel_btn.clicked.connect(self.reject)
        
        save_btn = self.save_btn = QPushButton("Save Command", container)
        save_btn.setStyleSheet("""
            QPushButton {
                background: #2563eb;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 7px 18px;
                font-weight: bold;
            }
            QPushButton:hover { background: #1d4ed8; }
        """)
        save_btn.clicked.connect(self.save)
        
        btn_box.addStretch()
        btn_box.addWidget(cancel_btn)
        btn_box.addWidget(save_btn)
        c_layout.addLayout(btn_box)
        
        layout.addWidget(container)
        self._watch_name(self.name_input)
        
        # Debounce timer for live inference as user types
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.timeout.connect(self._run_background_inference)

    def center_on_screen(self):
        center_widget_on_screen(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.center_on_screen()
        # If opening with an existing name but empty command, auto generate
        if self.name_input.text().strip() and not self.cmd_input.text().strip():
            self._trigger_ai_generation()

    def _on_name_text_changed(self, text: str):
        self._debounce_timer.stop()
        self._request_id += 1
        self._cancel_active_thread()
        if len(text.strip()) < 2:
            return
        # Only auto-trigger if not in edit mode or command input is blank / matched previous auto-gen
        cur_cmd = self.cmd_input.text().strip()
        if not cur_cmd or cur_cmd == self._last_generated_cmd:
            self._debounce_timer.start(450)

    def _cancel_active_thread(self):
        if self._generator_thread is not None and self._generator_thread.isRunning():
            self._generator_thread.cancel()

    def _cleanup_thread(self, thread: CommandAIGeneratorThread):
        _ACTIVE_AI_THREADS.discard(thread)
        if self._generator_thread is thread:
            self._generator_thread = None

    def _trigger_ai_generation(self):
        self._debounce_timer.stop()
        self._run_background_inference()

    def _run_background_inference(self):
        query = self.name_input.text().strip()
        if len(query) < 2:
            return
        
        self.source_badge.setText("Thinking...")
        self.source_badge.setStyleSheet("color: #93c5fd; font-size: 10px; font-weight: 600; padding: 2px 6px; background: rgba(59, 130, 246, 0.15); border-radius: 4px;")
        self.preview_code_lbl.setText("⚡ Analyzing natural language intent...")
        self.preview_card.show()
        
        self._cancel_active_thread()
        self._request_id += 1
        req_id = self._request_id

        thread = CommandAIGeneratorThread(query, parent=None, request_id=req_id)
        self._generator_thread = thread
        _ACTIVE_AI_THREADS.add(thread)
        thread.command_generated.connect(self._handle_command_generated)
        thread.finished.connect(lambda t=thread: self._cleanup_thread(t))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _handle_command_generated(self, query: str, syntax: str, source: str):
        sender = self.sender()
        req_id = getattr(sender, "request_id", None)
        self._on_command_generated(query, syntax, source, request_id=req_id)

    def _on_command_generated(self, query: str, syntax: str, source: str, request_id: Optional[int] = None):
        if request_id is not None and request_id != self._request_id:
            return
        if self.name_input.text().strip() != query:
            return
        
        if syntax:
            prev_generated = self._last_generated_cmd
            self._last_generated_cmd = syntax
            self.preview_code_lbl.setText(syntax)
            self.source_badge.setText(f"✓ {source}")
            self.source_badge.setStyleSheet("color: #6ee7b7; font-size: 10px; font-weight: 600; padding: 2px 6px; background: rgba(16, 185, 129, 0.15); border-radius: 4px;")
            self.preview_card.show()
            
            # Automatically populate command input if currently empty or holding prior auto-gen
            cur_cmd = self.cmd_input.text().strip()
            if not cur_cmd or cur_cmd == prev_generated:
                self.cmd_input.setText(syntax)
        else:
            self.preview_code_lbl.setText(f"# Executable syntax for: {query}")
            self.source_badge.setText("Template")

    def done(self, result):
        self._debounce_timer.stop()
        self._request_id += 1
        self._cancel_active_thread()
        super().done(result)

    def closeEvent(self, event):
        self._debounce_timer.stop()
        self._request_id += 1
        self._cancel_active_thread()
        super().closeEvent(event)

    def _accept_preview_syntax(self):
        code = self.preview_code_lbl.text().strip()
        if code:
            self.cmd_input.setText(code)
            self.cmd_input.setFocus()

    def save(self):
        k = self.name_input.text().strip()
        v = self.cmd_input.text().strip()
        if not k:
            self.error_lbl.setText("Command name/alias cannot be empty.")
            self.error_lbl.show()
            return
        if not v:
            self.error_lbl.setText("Shell command string cannot be empty.")
            self.error_lbl.show()
            return
            
        if self._store(records.COMMAND, k, v, self.orig_name if self.is_edit else ""):
            self.accept()

