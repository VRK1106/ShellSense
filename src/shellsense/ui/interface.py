import sys
import os

# Auto-resolve 'src' path for standalone execution
current_dir = os.path.dirname(os.path.abspath(__file__))
src_root = os.path.abspath(os.path.join(current_dir, "..", ".."))
if src_root not in sys.path:
    sys.path.insert(0, src_root)

import math
import re
import signal
import subprocess
import threading
import keyboard
import webbrowser
from ctypes import windll, wintypes
from PyQt6.QtWidgets import QApplication, QWidget, QLineEdit, QVBoxLayout, QSystemTrayIcon, QMenu, QLabel, QFrame, QHBoxLayout, QComboBox, QPushButton, QScrollArea, QGraphicsOpacityEffect, QDialog, QStyledItemDelegate, QCheckBox, QButtonGroup
from PyQt6.QtGui import QIcon, QAction
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QTimer, QThread, QPropertyAnimation, QEvent

from shellsense.services.brain_service import BrainService, get_brain
from shellsense.services import records
from shellsense.services.math_parser import HELP_EXAMPLES, HELP_MARKER, evaluate_help, evaluate_math
from shellsense.services.executor import CommandExecutor
from shellsense.ui.widgets import CommandState, DEFAULT_SHELL, build_shell_command, ScrollableLabel, ViewerTabWidget, TokenizedBar, SuggestionsDropdown
from shellsense.ui.dialogs import (VaultPasswordDialog, DestructiveConfirmDialog, WelcomeDialog, SnippetItemEditDialog,
                                   ShortcutItemEditDialog, CommandItemEditDialog, VaultItemEditDialog)
from shellsense.core import clipboard as win_clipboard
from shellsense.core.logger import logger
from shellsense.core.query_history import QueryHistory
from shellsense.core.constants import (
    CONVERSION_CATEGORIES_UNITS,
    CURRENCY_NAMES,
    TRANSLATE_LANGUAGES_MAP,
    TIMEZONE_NAMES
)

# Windows Constants for Session Notification and Power Resume
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_UNLOCK = 0x08
NOTIFY_FOR_THIS_SESSION = 0
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012

_ACTIVE_PREDICT_WORKERS: set[QThread] = set()


# One window width everywhere; the empty bar is the search row plus a one-line hint, so it never jumps.
BASE_SIZE = (620, 88)

FEEDBACK_NOTE = "Goes to the developer through Google Forms, without your name or email."


def build_app_icon() -> QIcon:
    """Draws the ShellSense mark (rounded dark tile with a blue prompt chevron); Windows has no theme icons."""
    from PyQt6.QtGui import QPixmap, QPainter, QColor, QPen
    from PyQt6.QtCore import QPointF, QRectF
    icon = QIcon()
    for size in (16, 24, 32, 48, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#1e293b"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
        pen = QPen(QColor("#60a5fa"), max(1.6, size * 0.11))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(size * 0.30, size * 0.30), QPointF(size * 0.52, size * 0.50), QPointF(size * 0.30, size * 0.70)])
        p.drawLine(QPointF(size * 0.58, size * 0.72), QPointF(size * 0.76, size * 0.72))
        p.end()
        icon.addPixmap(pm)
    return icon


class FullNameDelegate(QStyledItemDelegate):
    """Closed combo shows the short code; the dropdown list shows the full name stored in UserRole."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        full = index.data(Qt.ItemDataRole.UserRole)
        if full:
            option.text = full


class HotkeySignaler(QObject):
    signal = pyqtSignal()
    show_requested = pyqtSignal()  # an icon was clicked while the app was already running


class BrainPredictWorker(QThread):
    """Background worker for BrainService.predict so model loading never blocks the GUI thread."""
    prediction_ready = pyqtSignal(int, str, str, float)

    def __init__(self, brain, query: str, request_id: int, parent=None):
        super().__init__(parent)
        self.brain = brain
        self.query = query
        self.request_id = request_id
        self._cancel_event = threading.Event()

    def cancel(self):
        """Requests cooperative cancellation without calling QThread.terminate()."""
        self._cancel_event.set()
        self.requestInterruption()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set() or self.isInterruptionRequested()

    def run(self):
        if self.is_cancelled():
            return
        try:
            intent, confidence = self.brain.predict(self.query)
            if self.is_cancelled():
                return
            self.prediction_ready.emit(self.request_id, self.query, str(intent), float(confidence))
        except Exception as e:
            if not self.is_cancelled():
                logger.error(f"Background BrainService prediction error: {e}")
                self.prediction_ready.emit(self.request_id, self.query, "MODEL_UNAVAILABLE", 0.0)

class ShellSenseUI(QWidget):
    feedback_submitted_signal = pyqtSignal(int, bool, bool)  # request id, sent online, saved on this PC
    
    def setFixedSize(self, *args):
        super().setFixedSize(*args)
        if hasattr(self, 'divider') and hasattr(self, 'result_label'):
            has_results = (self.result_label.isVisible() or 
                           self.timer_widget.isVisible() or 
                           (hasattr(self, 'alarm_widget') and self.alarm_widget.isVisible()) or
                           self.alert_widget.isVisible() or
                           (hasattr(self, 'conversion_widget') and self.conversion_widget.isVisible()) or
                           (hasattr(self, 'feedback_panel') and self.feedback_panel.isVisible()))
            self.divider.setVisible(has_results)
            # An example prompt beside an answer or panel is stale noise.
            self._results_visible = has_results
            if hasattr(self, 'search_bar'):
                self.search_bar.setPlaceholderText("" if has_results else getattr(self, 'current_suggestion', "") or TokenizedBar.DEFAULT_PLACEHOLDER)
            if hasattr(self, 'hint_label'):
                self.hint_label.setVisible(not has_results and not getattr(self, '_preview_visible', False)
                                           and not (hasattr(self, 'translation_widget') and self.translation_widget.isVisible()))
            if hasattr(self, 'result_actions_widget'):
                self.result_actions_widget.setVisible(self.result_label.isVisible() and not getattr(self, '_preview_visible', False)
                                                      and not (hasattr(self, 'feedback_panel') and self.feedback_panel.isVisible()))
            self._sync_copied_button()

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, 'search_bar'):
            self.search_bar.setFocus()
    def __init__(self):
        super().__init__()
        logger.info("Initializing ShellSenseUI...")
        try:
            logger.info("Loading BrainService...")
            self.brain = get_brain()
            self.last_math_result = None
            self.query_history = QueryHistory()
            self._history_shown = ""
            self._preview_visible = False
            self._choices = []
            self._saved_clipboard = None  # change_count() of the copied text that is already saved
            self._preview_timer = QTimer(self)
            self._preview_timer.setSingleShot(True)
            self._preview_timer.setInterval(150)
            self._preview_timer.timeout.connect(self._update_live_preview)
            self.active_timers = []
            self._predict_worker = None
            self._predict_request_id = 0
            
            # Feedback States
            self.last_query = ""
            self.last_category = ""
            self.last_output = ""
            
            logger.info("Initializing UI...")
            self.initUI()
            
            # Install global event filter
            QApplication.instance().installEventFilter(self)
            
            logger.info("Initializing Tray...")
            self.initTray()
            
            # Register for Windows Session Notifications (Unlock events)
            logger.info("Scheduling Session Notifications...")
            QTimer.singleShot(500, self.register_session_notifications)
            
            self.signaler = HotkeySignaler()
            self.signaler.signal.connect(self.toggle_visibility, Qt.ConnectionType.QueuedConnection)
            self.signaler.show_requested.connect(lambda: self.show_bar("Icon"), Qt.ConnectionType.QueuedConnection)
            self.feedback_submitted_signal.connect(self.on_feedback_submitted)
            app_instance = QApplication.instance()
            if app_instance is not None:
                app_instance.aboutToQuit.connect(self._cancel_predict_worker)
            
            # Fallback watchdog timer (only started if WTS session notifications fail to register)
            self.hotkey_handle = None
            self.hotkey_timer = QTimer(self)
            self.hotkey_timer.setInterval(600000)
            self.hotkey_timer.timeout.connect(self.refresh_hotkey)
            
            logger.info("Refreshing initial hotkey...")
            self.refresh_hotkey(force=True)
            
            # Load any persisted timers from previous session
            logger.info("Loading persisted timers...")
            self.load_persisted_timers()
            
            # Preload suggestion pool so omnibar opens instantaneously with zero I/O
            self.suggestion_pool = []
            self.refresh_suggestion_pool()
            
            logger.info("ShellSenseUI Initialization Complete.")
        except Exception as e:
            logger.critical(f"Error during UI Initialization: {e}", exc_info=True)
            raise

    def refresh_suggestion_pool(self):
        try:
            # Built-in examples only: the user's own snippet and shortcut names must never appear unprompted.
            pool = ["10 USD to EUR", "5 miles to km", "timer 10m", "last download", "clean temp files", "lock screen",
                    "alarm 7:30 am", "translate", "show startup apps", "help"]
            import random
            random.shuffle(pool)
            self.suggestion_pool = pool
            self.suggestion_index = 0
        except Exception as e:
            logger.error(f"Error refreshing suggestion pool: {e}")
            self.suggestion_pool = [TokenizedBar.DEFAULT_PLACEHOLDER]
            self.suggestion_index = 0
    
    def start_background_timer(self, task, duration_ms, time_desc, save=True):
        if not hasattr(self, 'active_timers'):
            self.active_timers = []
            
        timer = QTimer(self)
        timer.setSingleShot(True)
        
        timer_info = {
            "task": task,
            "time_desc": time_desc,
            "timer": timer
        }
        self.active_timers.append(timer_info)
        
        if save:
            self.save_active_timers()
        
        def on_timeout():
            import winsound
            # 1. Native Windows Notification
            self.tray_icon.showMessage(
                "ShellSense Alert",
                f"Time is up: {task}",
                QSystemTrayIcon.MessageIcon.Information,
                10000
            )
            # 2. Audible alerts
            try:
                import threading
                def play_beeps():
                    import winsound
                    import time
                    for _ in range(3):
                        try:
                            winsound.Beep(1000, 600)
                        except Exception:
                            pass
                        time.sleep(1.0)
                threading.Thread(target=play_beeps, daemon=True).start()
            except Exception:
                pass
            
            # 3. Bring ShellSense bar to screen and show visual overlay alert & snooze options
            self.show_snooze_panel(task)
            
            if timer_info in self.active_timers:
                self.active_timers.remove(timer_info)
            timer.deleteLater()
            self.save_active_timers()
            
        timer.timeout.connect(on_timeout)
        timer.start(duration_ms)

    def submit_interactive_timer(self):
        val_str = self.timer_val_input.text().strip()
        if not val_str:
            return
        try:
            val = float(val_str)
            if not math.isfinite(val) or val <= 0:
                raise ValueError("Must be positive")
        except ValueError:
            self.timer_val_input.setStyleSheet("QLineEdit { border: 1px solid #ef4444; color: #ef4444; background-color: rgba(255, 255, 255, 15); border-radius: 6px; padding: 6px; }")
            return
            
        self.timer_val_input.setStyleSheet("") # reset
        unit_label = self.timer_unit_combo.currentText().lower()
        if unit_label.startswith("minute"):
            unit = "minute"
        elif unit_label.startswith("second"):
            unit = "second"
        else:
            unit = "hour"
            
        task = self.timer_task_input.text().strip()
        if not task:
            task = "Timer"
            
        from shellsense.services.timer_service import calculate_ms
        duration_ms = calculate_ms(val, unit)
        time_desc = f"{val} {unit}" + ("s" if val != 1 else "")
        
        self.last_query = f"timer {val} {unit}"
        self.last_category = "Timer (Interactive)"
        
        self.start_background_timer(task, duration_ms, time_desc)
        
        # Reset and hide form
        self.timer_widget.setVisible(False)
        self.search_bar.clear()
        
        # Show success message
        self.show_result_message(f"Timer set for '{task}' in {time_desc}!", show_actions=True, auto_hide=False)

    def set_timer_preset(self, val, unit):
        self.timer_val_input.setText(val)
        self.timer_unit_combo.setCurrentText(unit)
        self.timer_task_input.setFocus()

    def prepopulate_alarm_time(self):
        import datetime
        now = datetime.datetime.now()
        self.alarm_hour.setCurrentText(now.strftime("%I"))
        self.alarm_minute.setCurrentText(now.strftime("%M"))
        self.alarm_ampm.setCurrentText(now.strftime("%p"))
        self.alarm_task_input.clear()

    def submit_interactive_alarm(self):
        try:
            hour = int(self.alarm_hour.currentText())
            minute = int(self.alarm_minute.currentText())
        except ValueError:
            return
            
        ampm = self.alarm_ampm.currentText()
        task = self.alarm_task_input.text().strip() or "Alarm"
        
        # Parse into 24-hour format
        if ampm == "PM" and hour < 12:
            hour_24 = hour + 12
        elif ampm == "AM" and hour == 12:
            hour_24 = 0
        else:
            hour_24 = hour
            
        import datetime
        now = datetime.datetime.now()
        target_time = now.replace(hour=hour_24, minute=minute, second=0, microsecond=0)
        
        # If target time is in the past for today, set it for tomorrow
        if target_time <= now:
            target_time += datetime.timedelta(days=1)
            
        from shellsense.services.timer_service import clamp_duration_ms
        diff_ms = clamp_duration_ms((target_time - now).total_seconds() * 1000)
        time_desc = target_time.strftime("%I:%M %p")
        
        self.last_query = f"alarm {time_desc}"
        self.last_category = "Alarm (Interactive)"
        
        self.start_background_timer(task, diff_ms, f"Alarm at {time_desc}")
        
        # Reset and hide form
        self.alarm_widget.setVisible(False)
        self.search_bar.clear()
        
        # Show success message
        self.show_result_message(f"Alarm set for '{task}' at {time_desc}!", show_actions=True, auto_hide=False)

    def show_conversion_panel(self, category):
        self.current_conv_category = category
        
        # Format display title
        display_name = category.title()
        if category.lower() == "temp":
            display_name = "Temperature"
        elif category.lower() == "mass/weight":
            display_name = "Mass/Weight"
        elif category.lower() == "timezone":
            display_name = "Timezone"
        elif category.lower() == "number system":
            display_name = "Number System"
            
        self.conv_title_label.setText(display_name)
        
        units = CONVERSION_CATEGORIES_UNITS.get(category.lower(), [])
        
        full_names = {}
        if category.lower() == "currency":
            full_names = CURRENCY_NAMES
        elif category.lower() == "timezone":
            full_names = TIMEZONE_NAMES

        self.conv_from_combo.clear()
        self.conv_to_combo.clear()
        for combo in (self.conv_from_combo, self.conv_to_combo):
            for u in units:
                combo.addItem(u, full_names.get(u))
            combo.view().setMinimumWidth(340 if full_names else 0)
        
        # Select defaults (e.g. from index 0, to index 1 if available)
        if len(units) > 1:
            self.conv_to_combo.setCurrentIndex(1)
            
        self.result_label.setVisible(False)
        self.timer_widget.setVisible(False)
        if hasattr(self, 'alert_widget'):
            self.alert_widget.setVisible(False)
            
        self.conversion_widget.setVisible(True)
        
        is_timezone = (category.lower() == "timezone")
        self.conv_val_input.setVisible(not is_timezone)
        self.conv_time_hour.setVisible(is_timezone)
        self.conv_time_minute.setVisible(is_timezone)
        self.conv_time_ampm.setVisible(is_timezone)
        
        # Expand window height to support form
        self.setFixedSize(620, 160)
        self.center_on_screen()
        
        if is_timezone:
            import datetime
            now = datetime.datetime.now()
            hour_12 = now.hour % 12
            if hour_12 == 0:
                hour_12 = 12
            ampm_str = "PM" if now.hour >= 12 else "AM"
            
            self.conv_time_hour.setCurrentText(f"{hour_12:02d}")
            self.conv_time_minute.setCurrentText(f"{now.minute:02d}")
            self.conv_time_ampm.setCurrentText(ampm_str)
            
            QTimer.singleShot(10, self.conv_time_hour.setFocus)
        else:
            self.conv_val_input.clear()
            self.conv_val_input.setStyleSheet("")
            QTimer.singleShot(10, self.conv_val_input.setFocus)

    def submit_interactive_conversion(self):
        category_lower = self.current_conv_category.lower()
        is_timezone = (category_lower == "timezone")
        
        if is_timezone:
            hour = self.conv_time_hour.currentText()
            minute = self.conv_time_minute.currentText()
            ampm = self.conv_time_ampm.currentText()
            val_str = f"{hour}:{minute} {ampm}"
        else:
            val_str = self.conv_val_input.text().strip()
            if not val_str:
                return
            
        is_number_system = (category_lower == "number system")
        
        from_unit = self.conv_from_combo.currentText()
        to_unit = self.conv_to_combo.currentText()
        
        if is_number_system:
            valid = True
            from_unit_clean = from_unit.lower()
            if "bin" in from_unit_clean:
                valid = bool(re.fullmatch(r'-?[01]+', val_str))
            elif "oct" in from_unit_clean:
                valid = bool(re.fullmatch(r'-?[0-7]+', val_str))
            elif "hex" in from_unit_clean:
                valid = bool(re.fullmatch(r'-?[0-9a-fA-F]+', val_str))
            elif "dec" in from_unit_clean:
                valid = bool(re.fullmatch(r'-?[0-9]+', val_str))
                
            if not valid:
                self.conv_val_input.setStyleSheet("QLineEdit { border: 1px solid #ef4444; color: #ef4444; background-color: rgba(255, 255, 255, 15); border-radius: 6px; padding: 6px; }")
                return
            val = val_str
        else:
            if is_timezone:
                val = val_str
            else:
                supports_negative = category_lower in ("temperature", "temp")
                num_pattern = r'-?(?:\d+(?:\.\d*)?|\.\d+)' if supports_negative else r'(?:\d+(?:\.\d*)?|\.\d+)'
                try:
                    if not re.fullmatch(num_pattern, val_str):
                        raise ValueError("Invalid numeric format")
                    val = float(val_str)
                    if not math.isfinite(val):
                        raise ValueError("Non-finite value")
                    if val.is_integer():
                        val = int(val)
                except ValueError:
                    self.conv_val_input.setStyleSheet("QLineEdit { border: 1px solid #ef4444; color: #ef4444; background-color: rgba(255, 255, 255, 15); border-radius: 6px; padding: 6px; }")
                    return
                
        self.conv_val_input.setStyleSheet("") # reset
        
        # Extract the short code (e.g. "USD" or "EST") if it is currency or timezone
        if category_lower in ("currency", "timezone"):
            from_unit = from_unit.split(" ")[0].strip()
            to_unit = to_unit.split(" ")[0].strip()
            
        # Construct conversion query
        if is_number_system:
            query = f"{from_unit} {val} to {to_unit}"
        else:
            query = f"{val} {from_unit} to {to_unit}"
        
        self.last_query = query
        self.last_category = "Unit/Base Conversion (Interactive)"
        
        # Evaluate using conversion parser
        from shellsense.services.conversion_parser import evaluate_conversion
        success, result = evaluate_conversion(query)
        
        if success:
            res_str = f"Result: {result}"
        else:
            res_str = f"<span style='color: #ef4444;'>Error:</span> Conversion failed"
            
        # Hide conversion widget and show result label
        self.conversion_widget.setVisible(False)
        self.search_bar.clear()
        self.show_result_message(res_str, show_actions=True, auto_hide=False)

    def show_translation_panel(self):
        self.result_label.setVisible(False)
        self.timer_widget.setVisible(False)
        if hasattr(self, 'alert_widget'):
            self.alert_widget.setVisible(False)
        if hasattr(self, 'conversion_widget'):
            self.conversion_widget.setVisible(False)
            
        self.translation_widget.setVisible(True)
        self.trans_text_input.clear()
        self.trans_text_input.setStyleSheet("")
        
        try:
            self.trans_src_combo.view().setMinimumWidth(180)
            self.trans_dest_combo.view().setMinimumWidth(180)
        except Exception:
            pass
        
        # Select English to Tamil as default
        langs = sorted(list(TRANSLATE_LANGUAGES_MAP.keys()))
        if "English" in langs:
            self.trans_src_combo.setCurrentIndex(langs.index("English"))
        if "Tamil" in langs:
            self.trans_dest_combo.setCurrentIndex(langs.index("Tamil"))
        elif len(langs) > 1:
            self.trans_dest_combo.setCurrentIndex(1)
            
        self.setFixedSize(620, 160)
        self.center_on_screen()
        QTimer.singleShot(10, self.trans_text_input.setFocus)

    def submit_interactive_translation(self):
        phrase = self.trans_text_input.text().strip()
        if not phrase:
            return
            
        src_lang_name = self.trans_src_combo.currentText()
        dest_lang_name = self.trans_dest_combo.currentText()
        
        src_lang = TRANSLATE_LANGUAGES_MAP[src_lang_name]
        dest_lang = TRANSLATE_LANGUAGES_MAP[dest_lang_name]
        
        # Construct translation query
        query = f"translate {phrase} from {src_lang} to {dest_lang}"
        
        self.last_query = query
        self.last_category = "Translation (Interactive)"
        
        from shellsense.services.conversion_parser import evaluate_translation
        success, result = evaluate_translation(query, execute=True)

        if success:
            res_str = result
        else:
            res_str = f"<span style='color: #ef4444;'>Error:</span> Translation failed"
            
        self.translation_widget.setVisible(False)
        self.search_bar.clear()
        self.show_result_message(res_str, show_actions=True, auto_hide=False)

    def show_snooze_panel(self, task):
        self.current_alert_task = task
        self.alert_message_label.setText(f"Alert: Time is up for '{task}'!")
        
        self.result_label.setVisible(False)
        self.timer_widget.setVisible(False)
        self.alert_widget.setVisible(True)
        
        self.setFixedSize(620, 190)
        self.center_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        self.snooze_custom_val.clear()
        self.snooze_custom_val.setStyleSheet("QLineEdit { background-color: rgba(255, 255, 255, 15); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 6px; color: white; font-size: 13px; padding: 4px; font-family: 'Segoe UI', sans-serif; }")
        QTimer.singleShot(10, self.snooze_5_btn.setFocus)

    def snooze_timer(self, minutes):
        if not hasattr(self, 'current_alert_task') or not self.current_alert_task:
            return
            
        task = self.current_alert_task
        from shellsense.services.timer_service import clamp_duration_ms
        duration_ms = clamp_duration_ms(minutes * 60 * 1000)
        time_desc = f"{minutes} minute" + ("s" if minutes != 1 else "")
        
        # Start new snoozed background timer
        self.start_background_timer(task, duration_ms, time_desc)
        
        # Hide alert widget
        self.alert_widget.setVisible(False)
        
        # Show success confirm
        self.show_result_message(f"Snoozed '{task}' for {time_desc}!", show_actions=True, auto_hide=False)

    def snooze_timer_custom(self):
        val_str = self.snooze_custom_val.text().strip()
        if not val_str:
            return
        try:
            val = float(val_str)
            if not math.isfinite(val) or val <= 0:
                raise ValueError("Must be positive")
        except ValueError:
            self.snooze_custom_val.setStyleSheet("QLineEdit { border: 1px solid #ef4444; color: #ef4444; background-color: rgba(255, 255, 255, 15); border-radius: 6px; padding: 4px; }")
            return
        self.snooze_timer(val)

    def show_result_message(self, text, show_actions=True, auto_hide=False, choices=None):
        self._preview_timer.stop()
        self._preview_visible = False
        # Keep the question visible (the input is cleared after Enter): small muted echo above the answer.
        echo = ""
        q_echo = (getattr(self, "last_query", "") or "").strip()
        if q_echo and text != "Thinking..." and len(q_echo) <= 80:
            import html as _html
            echo = f"<span style='color: #94a3b8; font-size: 12px;'>{_html.escape(q_echo)}</span><br>"
        self.result_label.setText(echo + text)
        self.result_label.setVisible(True)
        if hasattr(self, 'divider'):
            self.divider.setVisible(True)
        
        # Store output for feedback (strip HTML tags)
        import re
        self.last_output = re.sub(r'<[^>]*>', '', text).strip()
        # Numbered multi-match lists: pressing 1-9 on the empty bar picks that item.
        self._choices = choices or (re.findall(r"\d\. <b>(.*?)</b>", text) if "Multiple items match" in text else [])
        
        if hasattr(self, 'feedback_panel'):
            self._reset_feedback()
            self.result_feedback_btn.setText("Feedback")
            self.result_feedback_btn.setEnabled(True)
            
        if hasattr(self, 'result_actions_widget'):
            self.result_actions_widget.setVisible(show_actions)
        # Size to content: one line of text is about 22 px.
        lines = (echo + text).count("<br>") + 1
        height = (178 if show_actions else 120) + 22 * lines
        self.setFixedSize(620, max(206 if show_actions else 150, min(height, 400)))
        self.center_on_screen()
        if hasattr(self, 'search_bar'):
            self.search_bar.blockSignals(True)
            self.search_bar.clear()
            self.search_bar.blockSignals(False)
            self.search_bar.setFocus()
        if auto_hide:
            QTimer.singleShot(1500, self.hide_and_clear)

    def set_feedback_rating(self, rating):
        self.selected_rating = rating
        self.rating_buttons[rating - 1].setChecked(True)
        self.feedback_submit_btn.setEnabled(True)
        self.feedback_comment_input.setFocus()

    def _reset_feedback(self):
        """Hide and empty the panel. A reply still on its way for the old request is then ignored."""
        self._feedback_request_id += 1
        self._feedback_close_timer.stop()
        self.feedback_panel.setVisible(False)
        self.feedback_panel.setEnabled(True)
        self.selected_rating = None
        self.rating_group.setExclusive(False)  # an exclusive group cannot be fully unchecked
        for btn in self.rating_buttons:
            btn.setChecked(False)
        self.rating_group.setExclusive(True)
        self.feedback_comment_input.clear()
        self.feedback_share_checkbox.setChecked(False)
        self.feedback_submit_btn.setText("Send")
        self.feedback_submit_btn.setEnabled(False)
        self._set_feedback_status()

    def _set_feedback_status(self, text="", color="#94a3b8"):
        self.feedback_status_label.setText(text or FEEDBACK_NOTE)
        self.feedback_status_label.setStyleSheet(f"color: {color}; font-size: 12px;")

    def open_feedback_panel(self):
        self._reset_feedback()
        self._height_before_feedback = self.height()
        self.feedback_panel.setVisible(True)
        extra = self.feedback_panel.sizeHint().height() - self.result_actions_widget.height()
        self.setFixedSize(620, self._height_before_feedback + max(0, extra))
        self.center_on_screen()
        self.rating_buttons[0].setFocus()

    def close_feedback_panel(self):
        """Back to the answer, at the size it had."""
        self._reset_feedback()
        self.setFixedSize(620, self._height_before_feedback)
        self.center_on_screen()
        self.search_bar.setFocus()

    def _resolve_shell_command(self, cmd: str) -> list[str]:
        from shellsense.core.preferences import get_pref
        return build_shell_command(cmd, get_pref("preferred_shell", DEFAULT_SHELL))

    def _on_command_bar_collected(self, payload: dict):
        cmd_type = payload.get("type")
        if cmd_type == "command":
            cmd = payload.get("command") or payload.get("value")
            if cmd:
                try:
                    cmd_args = self._resolve_shell_command(cmd)
                    logger.info(f"Executing collected command from TokenizedBar via {cmd_args[0]}")
                    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    subprocess.Popen(cmd_args, shell=False, creationflags=creation_flags)
                    self.show_result_message(f"⚡ Executed: <code>{cmd}</code>", show_actions=True, auto_hide=False)
                except Exception as e:
                    logger.error(f"Error executing collected command: {e}")
                    self.show_result_message(f"<span style='color: #ef4444;'>Execution Error:</span> {e}", show_actions=True, auto_hide=False)
        elif cmd_type == "password":
            self.show_result_message(f"🔒 Password securely saved in SQLite Vault: <b>{payload.get('key')}</b>", show_actions=False, auto_hide=True)
        elif cmd_type == "file":
            self.show_result_message(f"📁 File shortcut saved: <b>{payload.get('key')}</b>", show_actions=False, auto_hide=True)

    def _on_intent_selected(self, candidate: dict):
        cand_type = candidate.get("type")
        if cand_type == "locked_snippet":
            key_name = candidate.get("key_name", "")
            enc_val = candidate.get("enc_val", "")
            try:
                dialog = VaultPasswordDialog(key_name, enc_val, self)
                if dialog.exec() == QDialog.DialogCode.Accepted and dialog.decrypted_text:
                    try:
                        clipboard = QApplication.clipboard()
                        if clipboard:
                            clipboard.setText(dialog.decrypted_text)
                    except Exception:
                        pass
                    self.show_result_message(f"🔓 Unlocked & copied '{key_name}' to clipboard!", show_actions=True, auto_hide=False)
                else:
                    self.show_result_message("<span style='color: #ef4444;'>🔒 Access Denied: Incorrect or cancelled password prompt.</span>", show_actions=True, auto_hide=False)
            except Exception as e:
                logger.error(f"Error unlocking snippet dialog: {e}", exc_info=True)
                self.show_result_message(f"<span style='color: #ef4444;'>Error unlocking snippet: {e}</span>", show_actions=True, auto_hide=False)
            return
        elif cand_type == "direct_eval":
            res = candidate.get("result", "")
            self.last_math_result = res
            self.last_query = candidate.get("command", "")
            self.last_category = "Calculation / Conversion"
            self.last_output = res
            self.show_result_message(f"✅ Copied to clipboard: <b>{res}</b>", show_actions=True, auto_hide=False)
            return
        elif cand_type == "direct_action":
            # Direct action (timers, file downloads) - route into process_command
            cmd = candidate.get("command", "")
            if hasattr(self, 'search_bar'):
                self.search_bar.blockSignals(True)
                self.search_bar.setText(cmd)
                self.search_bar.blockSignals(False)
            self.process_command()
            return

        cmd = candidate.get("command", "")
        title = candidate.get("title", "")
        self.show_result_message(f"⚡ Ready to execute: <code>{cmd}</code> (Press Enter to run)", show_actions=True, auto_hide=False)

    def _feedback_payload(self, comment: str) -> dict:
        """Query and answer can hold private text (snippets, paths), so they need the user's tick."""
        share = self.feedback_share_checkbox.isChecked()
        return {
            "category": self.last_category or "Unknown",
            "query": (self.last_query if share else "") or "(not shared)",
            "output": (self.last_output if share else "") or "(not shared)",
            "rating": str(self.selected_rating),
            "comment": comment or "(none)",
        }

    def submit_feedback(self):
        if not self.selected_rating:
            self._set_feedback_status("Pick a rating from 1 to 5 first.", "#f87171")
            return

        payload = self._feedback_payload(self.feedback_comment_input.text().strip())
        request_id = self._feedback_request_id
        self.feedback_panel.setEnabled(False)  # one click sends one answer
        self._set_feedback_status("Sending...")
        
        # Submit in background thread
        def run_submission():
            import time
            from shellsense.core.config import FEEDBACK_URL, FEEDBACK_ENTRY_CATEGORY, FEEDBACK_ENTRY_QUERY, FEEDBACK_ENTRY_OUTPUT, FEEDBACK_ENTRY_RATING, FEEDBACK_ENTRY_COMMENT, FEEDBACK_ANONYMOUS_FIELDS
            success = False
            
            if FEEDBACK_URL:
                # Map payload keys to Google Form entries
                form_data = {
                    FEEDBACK_ENTRY_CATEGORY: payload["category"],
                    FEEDBACK_ENTRY_QUERY: payload["query"],
                    FEEDBACK_ENTRY_OUTPUT: payload["output"],
                    FEEDBACK_ENTRY_RATING: payload["rating"],
                    FEEDBACK_ENTRY_COMMENT: payload["comment"],
                    **FEEDBACK_ANONYMOUS_FIELDS,
                }
                
                import urllib.request
                import urllib.parse
                try:
                    encoded_data = urllib.parse.urlencode(form_data).encode('utf-8')
                    req = urllib.request.Request(FEEDBACK_URL, data=encoded_data, method='POST')
                    with urllib.request.urlopen(req, timeout=5) as response:
                        success = True
                except Exception as e:
                    logger.error(f"Failed to send feedback to Google Form: {e}")
                    success = False
            
            # Always keep a copy on this PC
            saved = False
            import json
            from shellsense.core.config import USER_DIR
            local_log_path = os.path.join(USER_DIR, "feedback_log.json")
            
            feedback_entry = {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                **payload,
                "submitted_online": success
            }
            
            try:
                log_data = []
                if os.path.exists(local_log_path):
                    with open(local_log_path, "r", encoding="utf-8") as f:
                        log_data = json.load(f)
                log_data.append(feedback_entry)
                with open(local_log_path, "w", encoding="utf-8") as f:
                    json.dump(log_data, f, indent=4)
                saved = True
            except Exception as e:
                logger.error(f"Failed to save feedback log locally: {e}")
            
            # Thread-safe GUI notification via pyqtSignal
            self.feedback_submitted_signal.emit(request_id, success, saved)
            
        import threading
        threading.Thread(target=run_submission, daemon=True).start()

    def on_feedback_submitted(self, request_id, sent, saved):
        if request_id != self._feedback_request_id:
            return  # the user closed the panel or moved on; leave the window alone
        if sent:
            self._set_feedback_status("Thank you. Your feedback was sent.", "#4ade80")
            self.result_feedback_btn.setText("Feedback sent")
            self.result_feedback_btn.setEnabled(False)
            self._feedback_close_timer.start()
            return
        self.feedback_panel.setEnabled(True)
        self.feedback_submit_btn.setText("Try again")
        self._set_feedback_status("Could not send it. " + ("A copy is saved on this PC." if saved else "Check your internet connection."),
                                  "#fbbf24")

    def copy_result_and_close(self):
        text = self.result_label.text().strip()
        if text.startswith("Result: "):
            text = text[8:]
        import re
        clean_text = re.sub(r'<[^>]*>', '', text)
        clipboard = QApplication.clipboard()
        clipboard.setText(clean_text)
        self.tray_icon.showMessage(
            "ShellSense",
            "Result copied to clipboard!",
            QSystemTrayIcon.MessageIcon.Information,
            2000
        )
        self.hide_and_clear()

    def hide_and_clear(self):
        self._choices = []
        if hasattr(self, 'placeholder_timer'):
            self.placeholder_timer.stop()
        if hasattr(self, 'typing_timer'):
            self.typing_timer.stop()
        self._cancel_predict_worker()
        self._preview_timer.stop()
        self._preview_visible = False
        self.result_label.setVisible(False)
        if hasattr(self, 'result_actions_widget'):
            self.result_actions_widget.setVisible(False)
        if hasattr(self, 'timer_widget'):
            self.timer_widget.setVisible(False)
        if hasattr(self, 'alarm_widget'):
            self.alarm_widget.setVisible(False)
        if hasattr(self, 'alert_widget'):
            self.alert_widget.setVisible(False)
        if hasattr(self, 'conversion_widget'):
            self.conversion_widget.setVisible(False)
        if hasattr(self, 'translation_widget'):
            self.translation_widget.setVisible(False)
        if hasattr(self, 'feedback_panel'):
            self._reset_feedback()
        self.setFixedSize(*BASE_SIZE)
        self.search_bar.clear()
        self.hide()

    def load_persisted_timers(self):
        import json
        import time
        
        from shellsense.core.config import TIMERS_PATH
        from shellsense.services.timer_service import validate_persisted_timers, clamp_duration_ms
        timers_file = TIMERS_PATH
        
        if not os.path.exists(timers_file):
            return
            
        try:
            with open(timers_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
        except Exception as e:
            logger.error(f"Error loading persisted timers: {e}")
            return
            
        validated = validate_persisted_timers(saved)
        now = time.time()
        updated_list = []
        
        for item in validated:
            task = item["task"]
            end_time = item["end_time"]
            time_desc = item["time_desc"]
                
            remaining_raw_ms = (end_time - now) * 1000.0
            if remaining_raw_ms <= 0:
                # Use a default arg in lambda to capture the value correctly in the loop
                QTimer.singleShot(1000, lambda t=task: self.trigger_missed_timer(t))
            else:
                remaining_ms = clamp_duration_ms(remaining_raw_ms)
                self.start_background_timer(task, remaining_ms, time_desc, save=False)
                updated_list.append(item)
                
        try:
            with open(timers_file, "w", encoding="utf-8") as f:
                json.dump(updated_list, f, indent=4)
        except Exception as e:
            logger.error(f"Error saving updated persisted timers: {e}")

    def save_active_timers(self):
        import json
        import time
        
        from shellsense.core.config import TIMERS_PATH
        timers_file = TIMERS_PATH
        
        saved_list = []
        for t in self.active_timers:
            remaining_ms = t["timer"].remainingTime()
            if remaining_ms > 0:
                end_time = time.time() + (remaining_ms / 1000.0)
                saved_list.append({
                    "task": t["task"],
                    "end_time": end_time,
                    "time_desc": t["time_desc"]
                })
                
        try:
            with open(timers_file, "w") as f:
                json.dump(saved_list, f, indent=4)
        except Exception as e:
            logger.error(f"Error saving persisted timers: {e}")

    def trigger_missed_timer(self, task):
        import winsound
        self.tray_icon.showMessage(
            "ShellSense Missed Alert",
            f"Missed alarm: {task}",
            QSystemTrayIcon.MessageIcon.Warning,
            10000
        )
        try:
            import threading
            def play_beeps():
                import winsound
                import time
                for _ in range(3):
                    try:
                        winsound.Beep(800, 600)
                    except Exception:
                        pass
                    time.sleep(1.0)
            threading.Thread(target=play_beeps, daemon=True).start()
        except Exception:
            pass
            
        self.show_snooze_panel(task)
    def register_session_notifications(self):
        # No WTS/nativeEvent hooks: overriding QWidget.nativeEvent crashes PyQt6 (access violation in
        # QtCore when the native window is created). The native RegisterHotKey survives lock/unlock/sleep,
        # so only the fallback keyboard hook needs the periodic watchdog below.
        registered = False
        native_ok = getattr(getattr(self, 'native_hotkey', None), 'registered', False)
        if not registered and not native_ok and hasattr(self, 'hotkey_timer') and not self.hotkey_timer.isActive():
            logger.info("Starting 10-minute fallback hotkey watchdog timer.")
            self.hotkey_timer.start(600000)
        return registered

    def _notify_hotkey_conflict(self):
        """Tell the user once when the hotkey is owned by another app or an input method."""
        if getattr(self, "_hotkey_conflict_shown", False):
            return
        self._hotkey_conflict_shown = True
        try:
            if hasattr(self, "tray_icon") and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    "ShellSense hotkey",
                    f"{self.native_hotkey.name} is used by another app or input method. "
                    "Click the tray icon to open ShellSense, or pick another shortcut in Settings.",
                    QSystemTrayIcon.MessageIcon.Warning, 8000)
        except Exception as e:
            logger.debug(f"Hotkey conflict notice failed: {e}")

    def refresh_hotkey(self, force=False):
        # Preferred: native RegisterHotKey (never dropped by Windows, zero idle cost).
        try:
            if getattr(self, "native_hotkey", None) is None:
                from shellsense.core.hotkey import NativeHotkey, current_hotkey
                self.native_hotkey = NativeHotkey(self.signaler.signal.emit, current_hotkey())
            if self.native_hotkey.registered and not force:
                return
            if self.native_hotkey.register():
                # Native works: remove any fallback keyboard hook so keys are not handled twice.
                if self.hotkey_handle is not None:
                    try:
                        keyboard.remove_hotkey(self.hotkey_handle)
                    except Exception:
                        pass
                    self.hotkey_handle = None
                if hasattr(self, 'hotkey_timer'):
                    self.hotkey_timer.stop()
                return
            self._notify_hotkey_conflict()
        except Exception as e:
            logger.error(f"Native hotkey setup failed, using keyboard hook: {e}")

        # Fallback: keyboard-library hook (only when the native hotkey is unavailable).
        try:
            if self.hotkey_handle is not None and not force:
                logger.debug("Hotkey already registered, skipping refresh.")
                return

            # Safely remove existing hotkey if it exists or if forcing a refresh
            if self.hotkey_handle is not None:
                try:
                    keyboard.remove_hotkey(self.hotkey_handle)
                except Exception:
                    pass
                self.hotkey_handle = None
            
            # Re-register
            self.hotkey_handle = keyboard.add_hotkey(self.native_hotkey.name.lower(), self.signaler.signal.emit)
            logger.info("Hotkey hook registered successfully.")
        except Exception as e:
            logger.error(f"Hotkey registration failed: {e}")
            self.hotkey_handle = None
    
    def change_hotkey(self, name: str):
        self._hotkey_conflict_shown = False
        self.native_hotkey.name = name
        self.refresh_hotkey(force=True)
        self._show_hotkey_name()

    def _show_hotkey_name(self):
        from shellsense.core.hotkey import current_hotkey
        name = current_hotkey()
        self.show_action.setText(f"Show ShellSense ({name})")
        self.tray_icon.setToolTip(f"ShellSense: {name}")

    def show_welcome(self):
        """First run only. Non-modal, so the hotkey it teaches works while it is open."""
        from shellsense.core.preferences import set_pref
        self._welcome = WelcomeDialog(self.native_hotkey.name, self.native_hotkey.registered)

        def try_it():
            self.show_bar("Welcome")
            self._fill_bar(WelcomeDialog.EXAMPLES[0][0])
        self._welcome.accepted.connect(try_it)
        self.signaler.signal.connect(self._welcome.reject)

        def finished(_):
            set_pref("welcomed", True)
            self.signaler.signal.disconnect(self._welcome.reject)
        self._welcome.finished.connect(finished)
        self._welcome.show()
        self._welcome.activateWindow()

    def initTray(self):
        self.tray_icon = QSystemTrayIcon(self)
        icon = build_app_icon()
        
        self.tray_icon.setIcon(icon) 
        
        self.tray_menu = QMenu(self)
        self.tray_menu.setStyleSheet("""
            QMenu {
                background-color: rgb(20, 20, 25);
                border: 1px solid rgba(255, 255, 255, 30);
                border-radius: 8px;
                padding: 4px;
            }
            QMenu::item {
                background-color: transparent;
                padding: 6px 20px;
                color: rgba(255, 255, 255, 200);
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: rgba(255, 255, 255, 20);
                color: white;
            }
            QMenu::separator {
                height: 1px;
                background-color: rgba(255, 255, 255, 20);
                margin: 4px 0px;
            }
        """)
        self.show_action = QAction(self)
        self.show_action.triggered.connect(lambda: self.show_bar("Tray menu"))
        
        hub_action = QAction("Open Records", self)
        hub_action.triggered.connect(lambda: self.open_storage_viewer())

        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)

        repair_action = QAction("Repair Hotkey", self)
        repair_action.triggered.connect(lambda: self.refresh_hotkey(force=True))
        
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(QApplication.quit)
        
        self.tray_menu.addAction(self.show_action)
        self.tray_menu.addAction(hub_action)
        self.tray_menu.addAction(settings_action)
        self.tray_menu.addAction(repair_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(quit_action)
        
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.show()
        self._show_hotkey_name()
        self.tray_icon.activated.connect(self.on_tray_activated)

    def open_settings(self):
        self.open_storage_viewer()
        viewer = self.storage_viewer_widget
        viewer.tab_widget.setCurrentWidget(viewer.settings_tab)

    def open_storage_viewer(self):
        """Opens the desktop SQLite Command & Storage Hub tabs dialog."""
        if not hasattr(self, '_storage_viewer_dialog') or self._storage_viewer_dialog is None:
            self._storage_viewer_dialog = QDialog()
            self._storage_viewer_dialog.setWindowTitle("ShellSense Hub — Storage & Preferences")
            self._storage_viewer_dialog.resize(860, 560)
            self._storage_viewer_dialog.setStyleSheet("""
                QDialog {
                    background-color: #0f1118;
                }
            """)
            dialog_layout = QVBoxLayout(self._storage_viewer_dialog)
            dialog_layout.setContentsMargins(14, 14, 14, 14)
            self.storage_viewer_widget = ViewerTabWidget(self._storage_viewer_dialog)
            self.storage_viewer_widget.hotkey_changed.connect(self.change_hotkey)
            dialog_layout.addWidget(self.storage_viewer_widget)
        self.storage_viewer_widget.refresh_all()
        # Explicit screen centering
        screen = QApplication.primaryScreen()
        if screen:
            geom = screen.availableGeometry()
            x = (geom.width() - self._storage_viewer_dialog.width()) // 2
            y = (geom.height() - self._storage_viewer_dialog.height()) // 2
            self._storage_viewer_dialog.move(x, y)
        self._storage_viewer_dialog.show()
        self._storage_viewer_dialog.raise_()
        self._storage_viewer_dialog.activateWindow()

    def on_tray_activated(self, reason):
        logger.info(f"Tray icon activated. Reason: {reason}")
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            logger.info("Tray icon clicked/double-clicked. Refreshing hotkey and toggling visibility.")
            self.refresh_hotkey(force=True) # Refresh hook immediately on manual interaction
            # Windows sends Trigger before DoubleClick; toggling on both would close the bar again.
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
                self.show_bar("Tray")
            else:
                self.toggle_visibility(trigger_source="Tray")
    
    def initUI(self):
        # Using Tool flag which is safer for background utilities
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        
        # 1. Main layout of QWidget
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        
        # 2. Central container holding frosted glass style
        self.container = QFrame(self)
        self.container.setObjectName("CentralContainer")
        self.container.setStyleSheet("""
            QFrame#CentralContainer {
                background-color: rgba(18, 20, 28, 0.98);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 12px;
            }
            QFrame#CentralContainer:focus-within {
                border: 1px solid rgba(59, 130, 246, 0.70);
                background-color: rgba(20, 24, 34, 0.99);
            }
        """)
        main_layout.addWidget(self.container)
        
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(12, 6, 12, 6)
        container_layout.setSpacing(6)
        
        # 3. Modern Minimalist TokenizedBar (Clean, distraction-free single-stage entry)
        self.search_bar = TokenizedBar(self.container)
        self.search_bar.setFixedHeight(44)
        self.suggestions_dropdown = None
        self.search_bar.returnPressed.connect(self.process_command)
        self.search_bar.textChanged.connect(self.on_text_changed)
        self.search_bar.command_collected.connect(self._on_command_bar_collected)
        self.search_bar.intent_selected.connect(self._on_intent_selected)
        self.search_bar.installEventFilter(self)
        self.search_bar.input_field.setAccessibleName("Command input")
        self.search_bar.input_field.setAccessibleDescription("Type a calculation, conversion, timer or app to open, then press Enter")
        container_layout.addWidget(self.search_bar)

        # One-line hint under the bar: recent queries when empty, key help while typing.
        self.hint_label = QLabel(self.container)
        self.hint_label.setFixedHeight(20)
        self.hint_label.setStyleSheet(
            "QLabel { background: transparent; border: none; color: #94a3b8; font-size: 12px;"
            " padding: 0px 14px; font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif; }")
        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(0, 0, 0, 0)
        hint_row.addWidget(self.hint_label, stretch=1)
        self.copied_btn = QPushButton("Save copied text", self.container)
        self.copied_btn.setToolTip("Or type: save this. ShellSense reads the copied text only when you ask.")
        self.copied_btn.setFixedHeight(20)
        self.copied_btn.setStyleSheet("""
            QPushButton {
                background: rgba(59, 130, 246, 0.16);
                border: 1px solid rgba(59, 130, 246, 0.45);
                border-radius: 6px;
                color: #93c5fd;
                font-size: 12px;
                padding: 0px 10px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif;
            }
            QPushButton:hover, QPushButton:focus { background: rgba(59, 130, 246, 0.35); color: #ffffff; }
        """)
        self.copied_btn.setVisible(False)
        self.copied_btn.clicked.connect(lambda: self.save_copied_text())
        hint_row.addWidget(self.copied_btn)
        container_layout.addLayout(hint_row)
        self._refresh_hint()

        # Placeholder rotation and typing timers (started only when shown)
        self.placeholder_timer = QTimer(self)
        self.placeholder_timer.timeout.connect(self.update_placeholder_suggestion)
        self.typing_timer = QTimer(self)
        self.typing_timer.timeout.connect(self.type_next_char)
        self.current_suggestion = ""
        self.typing_index = 0
        
        # 4. Divider Line
        self.divider = QFrame(self.container)
        self.divider.setFrameShape(QFrame.Shape.HLine)
        self.divider.setStyleSheet("background-color: rgba(255, 255, 255, 25); max-height: 1px; border: none; margin: 0px 10px;")
        self.divider.setVisible(False)
        container_layout.addWidget(self.divider)
        
        # 5. Results Label Widget
        self.result_label = ScrollableLabel(self.container)
        self.result_label.setWordWrap(True)
        self.result_label.setVisible(False)
        self.result_label.setStyleSheet("""
            QLabel {
                background: transparent;
                border: none;
                color: #e2e8f0;
                font-size: 15px;
                padding: 6px 16px;
                font-family: 'Segoe UI', 'Inter', sans-serif;
            }
        """)
        container_layout.addWidget(self.result_label)
        self.result_label.setAccessibleName("Result")
        self.result_label.linkActivated.connect(self._on_result_link)
        
        # 5b. Result Actions Widget
        self.result_actions_widget = QFrame(self.container)
        self.result_actions_widget.setObjectName("ResultActionsWidget")
        self.result_actions_widget.setVisible(False)
        self.result_actions_widget.setStyleSheet("""
            QFrame#ResultActionsWidget {
                background: transparent;
                border: none;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 7px;
                color: #e2e8f0;
                font-size: 12px;
                font-weight: 500;
                padding: 6px 14px;
                font-family: 'Segoe UI Variable Text', 'Segoe UI', -apple-system, sans-serif;
                min-width: 90px;
            }
            QPushButton:hover {
                background-color: rgba(59, 130, 246, 0.22);
                border-color: rgba(59, 130, 246, 0.45);
                color: #ffffff;
            }
            QPushButton:pressed {
                background-color: rgba(59, 130, 246, 0.35);
            }
            QPushButton:focus {
                border: 1px solid rgba(59, 130, 246, 0.5);
                outline: none;
            }
            QPushButton#SecondaryAction {
                background-color: transparent;
                border-color: transparent;
                color: #94a3b8;
                min-width: 60px;
            }
            QPushButton#SecondaryAction:hover {
                color: #e2e8f0;
            }
            QPushButton#SecondaryAction:disabled {
                color: #4ade80;
            }
        """)
        
        result_actions_layout = QHBoxLayout(self.result_actions_widget)
        result_actions_layout.setContentsMargins(10, 0, 10, 5)
        result_actions_layout.setSpacing(8)
        
        result_actions_layout.addStretch()
        
        self.result_feedback_btn = QPushButton("Feedback", self.result_actions_widget)
        self.result_feedback_btn.setObjectName("SecondaryAction")
        self.result_feedback_btn.clicked.connect(self.open_feedback_panel)
        result_actions_layout.addWidget(self.result_feedback_btn)
        
        self.result_close_btn = QPushButton("Close [Esc/Enter]", self.result_actions_widget)
        self.result_close_btn.clicked.connect(self.hide_and_clear)
        result_actions_layout.addWidget(self.result_close_btn)
        
        container_layout.addWidget(self.result_actions_widget)

        # Build interactive Timer form widget
        self.timer_widget = QFrame(self.container)
        self.timer_widget.setObjectName("TimerWidget")
        self.timer_widget.setVisible(False)
        self.timer_widget.setStyleSheet("""
            QFrame#TimerWidget {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffffff;
                font-family: 'Segoe UI', sans-serif;
                font-size: 14px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
            }
            QLineEdit:focus {
                border: 1px solid rgba(255, 255, 255, 0.4);
                background-color: rgba(255, 255, 255, 20);
                outline: none;
            }
            QComboBox {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
                min-width: 90px;
            }
            QComboBox:focus {
                border: 1px solid rgba(255, 255, 255, 0.4);
                background-color: rgba(255, 255, 255, 20);
                outline: none;
            }
            QComboBox::drop-down {
                border: none;
                background: transparent;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1a24;
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.15);
                selection-background-color: rgba(255, 255, 255, 30);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 12px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 35);
            }
            QPushButton:focus {
                border: 1px solid rgba(255, 255, 255, 0.4);
                outline: none;
            }
        """)
        
        timer_layout = QVBoxLayout(self.timer_widget)
        timer_layout.setContentsMargins(10, 5, 10, 5)
        timer_layout.setSpacing(8)
        
        row1_layout = QHBoxLayout()
        row1_layout.setSpacing(8)
        
        title_label = QLabel("Set Timer:", self.timer_widget)
        title_label.setToolTip("Shortcut: type timer 5 min tea in the bar")
        title_label.setStyleSheet("font-weight: 500; color: #ffffff; font-size: 15px;")
        row1_layout.addWidget(title_label)
        
        row1_layout.addStretch()
        
        self.timer_val_input = QLineEdit(self.timer_widget)
        self.timer_val_input.setPlaceholderText("Duration")
        self.timer_val_input.setToolTip("Or type it in the bar: timer 5 min tea")
        self.timer_val_input.setFixedWidth(80)
        row1_layout.addWidget(self.timer_val_input)
        
        self.timer_unit_combo = QComboBox(self.timer_widget)
        self.timer_unit_combo.addItems(["Minutes", "Seconds", "Hours"])
        row1_layout.addWidget(self.timer_unit_combo)
        
        timer_layout.addLayout(row1_layout)

        # Timer Presets Row
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        preset_label = QLabel("Presets:", self.timer_widget)
        preset_label.setStyleSheet("color: rgba(255, 255, 255, 180); font-size: 12px;")
        preset_row.addWidget(preset_label)
        
        presets = [("5m", "5", "Minutes"), ("10m", "10", "Minutes"), ("15m", "15", "Minutes"), ("30m", "30", "Minutes"), ("1h", "1", "Hours")]
        for label, val, unit in presets:
            pbtn = QPushButton(label, self.timer_widget)
            pbtn.setFixedWidth(45)
            pbtn.setFixedHeight(24)
            pbtn.setStyleSheet("""
                QPushButton {
                    background-color: rgba(255, 255, 255, 15);
                    border: 1px solid rgba(255, 255, 255, 0.1);
                    border-radius: 4px;
                    color: rgba(255, 255, 255, 220);
                    font-size: 11px;
                    font-weight: 500;
                    padding: 0px;
                }
                QPushButton:hover {
                    background-color: rgba(255, 255, 255, 30);
                    color: white;
                }
            """)
            pbtn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            def make_setter(v=val, u=unit):
                return lambda: self.set_timer_preset(v, u)
            pbtn.clicked.connect(make_setter())
            preset_row.addWidget(pbtn)
        preset_row.addStretch()
        timer_layout.addLayout(preset_row)
        
        self.timer_task_input = QLineEdit(self.timer_widget)
        self.timer_task_input.setPlaceholderText("Reminder message (e.g. check the oven, sleep, eat)")
        timer_layout.addWidget(self.timer_task_input)
        
        row3_layout = QHBoxLayout()
        self.timer_close_btn = QPushButton("Close", self.timer_widget)
        self.timer_close_btn.clicked.connect(self.hide_and_clear)
        self.start_timer_btn = QPushButton("Start Timer", self.timer_widget)
        self.start_timer_btn.clicked.connect(self.submit_interactive_timer)
        row3_layout.addStretch()
        row3_layout.addWidget(self.timer_close_btn)
        row3_layout.addWidget(self.start_timer_btn)
        timer_layout.addLayout(row3_layout)
        
        self.timer_val_input.returnPressed.connect(self.submit_interactive_timer)
        self.timer_task_input.returnPressed.connect(self.submit_interactive_timer)
        container_layout.addWidget(self.timer_widget)

        # Build interactive Alarm form widget
        self.alarm_widget = QFrame(self.container)
        self.alarm_widget.setObjectName("AlarmWidget")
        self.alarm_widget.setVisible(False)
        self.alarm_widget.setStyleSheet("""
            QFrame#AlarmWidget {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffffff;
                font-family: 'Segoe UI', sans-serif;
                font-size: 14px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
            }
            QComboBox {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
                min-width: 60px;
            }
            QComboBox::drop-down {
                border: none;
                background: transparent;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1a24;
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.15);
                selection-background-color: rgba(255, 255, 255, 30);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 12px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 35);
            }
        """)
        
        alarm_layout = QVBoxLayout(self.alarm_widget)
        alarm_layout.setContentsMargins(10, 5, 10, 5)
        alarm_layout.setSpacing(8)
        
        arow1_layout = QHBoxLayout()
        arow1_layout.setSpacing(8)
        
        atitle_label = QLabel("Set Alarm:", self.alarm_widget)
        atitle_label.setStyleSheet("background: transparent; font-weight: 500; color: #ffffff; font-size: 15px;")
        arow1_layout.addWidget(atitle_label)
        
        arow1_layout.addStretch()
        
        # Hour dropdown
        self.alarm_hour = QComboBox(self.alarm_widget)
        self.alarm_hour.addItems([f"{i:02d}" for i in range(1, 13)])
        arow1_layout.addWidget(self.alarm_hour)
        
        # Minute dropdown
        self.alarm_minute = QComboBox(self.alarm_widget)
        self.alarm_minute.addItems([f"{i:02d}" for i in range(60)])
        arow1_layout.addWidget(self.alarm_minute)
        
        # AM/PM dropdown
        self.alarm_ampm = QComboBox(self.alarm_widget)
        self.alarm_ampm.addItems(["AM", "PM"])
        arow1_layout.addWidget(self.alarm_ampm)
        
        alarm_layout.addLayout(arow1_layout)
        
        self.alarm_task_input = QLineEdit(self.alarm_widget)
        self.alarm_task_input.setPlaceholderText("Alarm message (e.g. daily standup, catch the train)")
        alarm_layout.addWidget(self.alarm_task_input)
        
        arow3_layout = QHBoxLayout()
        self.alarm_close_btn = QPushButton("Close", self.alarm_widget)
        self.alarm_close_btn.clicked.connect(self.hide_and_clear)
        self.start_alarm_btn = QPushButton("Set Alarm", self.alarm_widget)
        self.start_alarm_btn.clicked.connect(self.submit_interactive_alarm)
        arow3_layout.addStretch()
        arow3_layout.addWidget(self.alarm_close_btn)
        arow3_layout.addWidget(self.start_alarm_btn)
        alarm_layout.addLayout(arow3_layout)
        
        self.alarm_task_input.returnPressed.connect(self.submit_interactive_alarm)
        container_layout.addWidget(self.alarm_widget)
        
        # Build interactive Conversion widget
        self.conversion_widget = QFrame(self.container)
        self.conversion_widget.setObjectName("ConversionWidget")
        self.conversion_widget.setVisible(False)
        self.conversion_widget.setStyleSheet("""
            QFrame#ConversionWidget {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffffff;
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 14px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
            }
            QComboBox {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
                min-width: 80px;
            }
            QComboBox::drop-down {
                border: none;
                background: transparent;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1a24;
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.15);
                selection-background-color: rgba(255, 255, 255, 30);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 12px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 35);
            }
        """)
        
        conv_layout = QHBoxLayout(self.conversion_widget)
        conv_layout.setContentsMargins(10, 5, 10, 5)
        conv_layout.setSpacing(8)
        
        self.conv_title_label = QLabel("Conversion:", self.conversion_widget)
        self.conv_title_label.setStyleSheet("font-weight: 500; color: #ffffff; font-size: 15px;")
        conv_layout.addWidget(self.conv_title_label)
        conv_layout.addStretch()
        
        self.conv_val_input = QLineEdit(self.conversion_widget)
        self.conv_val_input.setPlaceholderText("Value...")
        self.conv_val_input.setFixedWidth(80)
        conv_layout.addWidget(self.conv_val_input)
        
        self.conv_time_hour = QComboBox(self.conversion_widget)
        self.conv_time_hour.addItems([f"{i:02d}" for i in range(1, 13)])
        self.conv_time_hour.setFixedWidth(55)
        self.conv_time_hour.setVisible(False)
        conv_layout.addWidget(self.conv_time_hour)
        
        self.conv_time_minute = QComboBox(self.conversion_widget)
        self.conv_time_minute.addItems([f"{i:02d}" for i in range(0, 60)])
        self.conv_time_minute.setFixedWidth(55)
        self.conv_time_minute.setVisible(False)
        conv_layout.addWidget(self.conv_time_minute)
        
        self.conv_time_ampm = QComboBox(self.conversion_widget)
        self.conv_time_ampm.addItems(["AM", "PM"])
        self.conv_time_ampm.setFixedWidth(65)
        self.conv_time_ampm.setVisible(False)
        conv_layout.addWidget(self.conv_time_ampm)
        
        self.conv_from_combo = QComboBox(self.conversion_widget)
        self.conv_from_combo.setItemDelegate(FullNameDelegate(self.conv_from_combo))
        conv_layout.addWidget(self.conv_from_combo)
        
        to_label = QLabel("to", self.conversion_widget)
        to_label.setStyleSheet("color: rgba(255, 255, 255, 150);")
        conv_layout.addWidget(to_label)
        
        self.conv_to_combo = QComboBox(self.conversion_widget)
        self.conv_to_combo.setItemDelegate(FullNameDelegate(self.conv_to_combo))
        conv_layout.addWidget(self.conv_to_combo)
        
        self.conv_convert_btn = QPushButton("Convert", self.conversion_widget)
        self.conv_convert_btn.clicked.connect(self.submit_interactive_conversion)
        conv_layout.addWidget(self.conv_convert_btn)
        
        self.conv_val_input.returnPressed.connect(self.submit_interactive_conversion)
        container_layout.addWidget(self.conversion_widget)
        
        # Build interactive Translation widget
        self.translation_widget = QFrame(self.container)
        self.translation_widget.setObjectName("TranslationWidget")
        self.translation_widget.setVisible(False)
        self.translation_widget.setStyleSheet("""
            QFrame#TranslationWidget {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffffff;
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 14px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
            }
            QComboBox {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
                min-width: 80px;
            }
            QComboBox::drop-down {
                border: none;
                background: transparent;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1a24;
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.15);
                selection-background-color: rgba(255, 255, 255, 30);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 12px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 35);
            }
        """)
        
        trans_layout = QHBoxLayout(self.translation_widget)
        trans_layout.setContentsMargins(10, 5, 10, 5)
        trans_layout.setSpacing(8)
        
        self.trans_title_label = QLabel("Translation:", self.translation_widget)
        self.trans_title_label.setStyleSheet("font-weight: 500; color: #ffffff; font-size: 15px;")
        trans_layout.addWidget(self.trans_title_label)
        trans_layout.addStretch()
        
        self.trans_text_input = QLineEdit(self.translation_widget)
        self.trans_text_input.setPlaceholderText("Enter text...")
        self.trans_text_input.setFixedWidth(120)
        trans_layout.addWidget(self.trans_text_input)
        
        self.trans_src_combo = QComboBox(self.translation_widget)
        trans_layout.addWidget(self.trans_src_combo)
        
        to_trans_label = QLabel("to", self.translation_widget)
        to_trans_label.setStyleSheet("color: rgba(255, 255, 255, 150);")
        trans_layout.addWidget(to_trans_label)
        
        self.trans_dest_combo = QComboBox(self.translation_widget)
        trans_layout.addWidget(self.trans_dest_combo)
        
        self.trans_translate_btn = QPushButton("Translate", self.translation_widget)
        self.trans_translate_btn.clicked.connect(self.submit_interactive_translation)
        trans_layout.addWidget(self.trans_translate_btn)
        
        self.trans_text_input.returnPressed.connect(self.submit_interactive_translation)
        
        langs = sorted(list(TRANSLATE_LANGUAGES_MAP.keys()))
        self.trans_src_combo.addItems(langs)
        self.trans_dest_combo.addItems(langs)
        
        container_layout.addWidget(self.translation_widget)
        
        # Build interactive Alert/Snooze widget
        self.alert_widget = QFrame(self.container)
        self.alert_widget.setObjectName("AlertWidget")
        self.alert_widget.setVisible(False)
        self.alert_widget.setStyleSheet("""
            QFrame#AlertWidget {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffb86c;
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 14px;
                font-weight: 500;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                padding: 4px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 20);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 10px;
                font-family: 'Segoe UI', 'Inter', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 35);
            }
        """)
        
        alert_layout = QVBoxLayout(self.alert_widget)
        alert_layout.setContentsMargins(10, 5, 10, 5)
        alert_layout.setSpacing(10)
        
        self.alert_message_label = QLabel("Alert: Time is up!", self.alert_widget)
        self.alert_message_label.setWordWrap(True)
        alert_layout.addWidget(self.alert_message_label)
        
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(6)
        
        self.snooze_5_btn = QPushButton("Snooze 5m", self.alert_widget)
        self.snooze_5_btn.clicked.connect(lambda: self.snooze_timer(5))
        btn_layout.addWidget(self.snooze_5_btn)
        
        self.snooze_10_btn = QPushButton("Snooze 10m", self.alert_widget)
        self.snooze_10_btn.clicked.connect(lambda: self.snooze_timer(10))
        btn_layout.addWidget(self.snooze_10_btn)
        
        self.snooze_20_btn = QPushButton("Snooze 20m", self.alert_widget)
        self.snooze_20_btn.clicked.connect(lambda: self.snooze_timer(20))
        btn_layout.addWidget(self.snooze_20_btn)
        
        btn_layout.addStretch()
        
        self.snooze_custom_val = QLineEdit(self.alert_widget)
        self.snooze_custom_val.setPlaceholderText("mins...")
        self.snooze_custom_val.setFixedWidth(55)
        btn_layout.addWidget(self.snooze_custom_val)
        
        self.snooze_custom_btn = QPushButton("Snooze", self.alert_widget)
        self.snooze_custom_btn.clicked.connect(self.snooze_timer_custom)
        btn_layout.addWidget(self.snooze_custom_btn)
        
        self.snooze_close_btn = QPushButton("Close", self.alert_widget)
        self.snooze_close_btn.clicked.connect(self.hide_and_clear)
        btn_layout.addWidget(self.snooze_close_btn)
        
        alert_layout.addLayout(btn_layout)
        container_layout.addWidget(self.alert_widget)
        
        self.snooze_custom_val.returnPressed.connect(self.snooze_timer_custom)
        
        # Build interactive Feedback widget
        self.feedback_panel = QFrame(self.container)
        self.feedback_panel.setObjectName("FeedbackPanel")
        self.feedback_panel.setVisible(False)
        self.feedback_panel.setStyleSheet("""
            QFrame#FeedbackPanel {
                background: transparent;
                border: none;
            }
            QLabel {
                border: none;
                background: transparent;
                color: #ffffff;
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 14px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 14px;
                padding: 6px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 15);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 6px;
                color: white;
                font-size: 13px;
                font-weight: 500;
                padding: 6px 12px;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 30);
            }
            QPushButton:checked {
                background-color: rgba(0, 122, 255, 180);
                border-color: rgba(0, 122, 255, 255);
            }
            QPushButton:focus, QLineEdit:focus {
                border-color: rgba(59, 130, 246, 0.8);
                outline: none;
            }
            QPushButton:disabled {
                color: rgba(255, 255, 255, 0.35);
            }
        """)

        feedback_layout = QVBoxLayout(self.feedback_panel)
        feedback_layout.setContentsMargins(10, 5, 10, 5)
        feedback_layout.setSpacing(8)

        # Rating row
        rating_row = QHBoxLayout()
        rating_row.setSpacing(6)
        
        rate_title = QLabel("How good was this answer?", self.feedback_panel)
        rate_title.setStyleSheet("font-weight: 500; color: #ffffff;")
        rating_row.addWidget(rate_title)
        rating_row.addStretch()

        self.rating_buttons = []
        self.rating_group = QButtonGroup(self.feedback_panel)
        self.selected_rating = None
        self._feedback_request_id = 0
        self._height_before_feedback = BASE_SIZE[1]
        self._feedback_close_timer = QTimer(self)
        self._feedback_close_timer.setSingleShot(True)
        self._feedback_close_timer.setInterval(1500)
        self._feedback_close_timer.timeout.connect(self.close_feedback_panel)
        rating_ends = {1: "1, poor", 5: "5, great"}
        rating_row.addWidget(QLabel("Poor", self.feedback_panel))

        # Build 1-5 rating buttons
        for i in range(1, 6):
            btn = QPushButton(str(i), self.feedback_panel)
            btn.setCheckable(True)
            btn.setFixedWidth(30)
            btn.setFixedHeight(30)
            btn.setAccessibleName(f"Rating {rating_ends.get(i, i)}")
            btn.setStyleSheet("""
                QPushButton {
                    background-color: rgba(255, 255, 255, 15);
                    border: 1px solid rgba(255, 255, 255, 0.15);
                    border-radius: 15px;
                    padding: 0;
                    color: white;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: rgba(255, 255, 255, 30);
                }
                QPushButton:checked {
                    background-color: rgba(0, 122, 255, 200);
                    border-color: rgba(0, 122, 255, 255);
                    color: white;
                }
                QPushButton:focus {
                    border: 2px solid #60a5fa;
                    outline: none;
                }
            """)
            btn.clicked.connect(lambda checked, r=i: self.set_feedback_rating(r))
            rating_row.addWidget(btn)
            self.rating_buttons.append(btn)
            self.rating_group.addButton(btn)
        rating_row.addWidget(QLabel("Great", self.feedback_panel))

        feedback_layout.addLayout(rating_row)

        # Suggestion row
        comment_row = QHBoxLayout()
        comment_row.setSpacing(8)

        self.feedback_comment_input = QLineEdit(self.feedback_panel)
        self.feedback_comment_input.setPlaceholderText("What should be better? (optional)")
        comment_row.addWidget(self.feedback_comment_input)

        self.feedback_submit_btn = QPushButton("Send", self.feedback_panel)
        self.feedback_submit_btn.clicked.connect(self.submit_feedback)
        self.feedback_comment_input.returnPressed.connect(self.submit_feedback)
        comment_row.addWidget(self.feedback_submit_btn)

        self.feedback_cancel_btn = QPushButton("Cancel", self.feedback_panel)
        self.feedback_cancel_btn.clicked.connect(self.close_feedback_panel)
        comment_row.addWidget(self.feedback_cancel_btn)
        
        feedback_layout.addLayout(comment_row)

        self.feedback_share_checkbox = QCheckBox("Also send what I typed and the answer", self.feedback_panel)
        self.feedback_share_checkbox.setStyleSheet("color: #e2e8f0; font-size: 12px;")
        feedback_layout.addWidget(self.feedback_share_checkbox)

        # One line for the privacy note and the sending status, so the panel never changes height.
        self.feedback_status_label = QLabel("", self.feedback_panel)
        feedback_layout.addWidget(self.feedback_status_label)
        self._reset_feedback()

        container_layout.addWidget(self.feedback_panel)

        # No open/close fade: the bar is opened with a hotkey many times a day and must feel instant.
        self.setFixedSize(*BASE_SIZE)
        self.center_on_screen()

    def center_on_screen(self):
        """Centers the window on the primary screen."""
        screen = QApplication.primaryScreen()
        if screen:
            screen_geometry = screen.availableGeometry()
            x = (screen_geometry.width() - self.width()) // 2
            y = (screen_geometry.height() - self.height()) // 2
            self.move(x, y)

    def on_text_changed(self):
        # Reset math results, clear error states, and collapse UI if the search query is modified
        self.last_math_result = None
        if self.search_bar.text() != self._history_shown:
            # User edited a recalled entry (or typed fresh): leave history browsing.
            self.query_history.reset()
            self._history_shown = ""
        self._cancel_predict_worker()
        self._preview_timer.start()
        self._refresh_hint()
        if self._preview_visible and self.search_bar.text().strip():
            # A live preview is showing: keep the window steady; the debounced update refreshes it.
            return
        self._preview_visible = False
        if self.result_label.isVisible() or (hasattr(self, 'result_actions_widget') and self.result_actions_widget.isVisible()):
            self.result_label.setVisible(False)
            self._choices = []  # the numbers belong to the answer that just closed
            if hasattr(self, 'feedback_panel'):
                self._reset_feedback()
            if hasattr(self, 'result_actions_widget'):
                self.result_actions_widget.setVisible(False)
            if hasattr(self, 'divider'):
                self.divider.setVisible(False)
            self.setFixedSize(*BASE_SIZE)
            self.center_on_screen()
            
        # Collapse timer widget if search bar text is edited to something other than timer triggers
        if hasattr(self, 'timer_widget') and self.timer_widget.isVisible():
            txt = self.search_bar.text().strip().lower()
            if txt not in ('timer', 'timers', 'set timer', 'set a timer', 'timer pane'):
                self.timer_widget.setVisible(False)
                self.setFixedSize(*BASE_SIZE)
                self.center_on_screen()
                
        # Collapse alarm widget if search bar text is edited to something other than alarm triggers
        if hasattr(self, 'alarm_widget') and self.alarm_widget.isVisible():
            txt = self.search_bar.text().strip().lower()
            if txt not in ('alarm', 'alarms', 'set alarm', 'set a alarm', 'set an alarm', 'alarm pane'):
                self.alarm_widget.setVisible(False)
                self.setFixedSize(*BASE_SIZE)
                self.center_on_screen()
                
        # Collapse alert widget if user types a new command
        if hasattr(self, 'alert_widget') and self.alert_widget.isVisible():
            self.alert_widget.setVisible(False)
            self.setFixedSize(*BASE_SIZE)
            self.center_on_screen()
            
        # Collapse conversion widget if search bar text is edited to something other than bare category words
        if hasattr(self, 'conversion_widget') and self.conversion_widget.isVisible():
            txt = self.search_bar.text().strip().lower()
            categories = ('length', 'distance', 'area', 'volume', 'weight', 'mass', 'mass/weight', 'speed', 'pressure', 'power', 'temperature', 'temp', 'currency', 'timezone', 'tz', 'time', 'timezone conversion', 'time conversion', 'number system', 'number conversion', 'number system conversion', 'base conversion', 'base', 'number base')
            if txt not in categories:
                self.conversion_widget.setVisible(False)
                self.setFixedSize(*BASE_SIZE)
                self.center_on_screen()

        # Collapse translation widget if search bar text is edited to something other than translation keywords
        if hasattr(self, 'translation_widget') and self.translation_widget.isVisible():
            txt = self.search_bar.text().strip().lower()
            trans_keywords = ("translate", "translation", "translate language", "translation pane")
            if txt not in trans_keywords:
                self.translation_widget.setVisible(False)
                self.setFixedSize(*BASE_SIZE)
                self.center_on_screen()

    def _refresh_hint(self):
        if not hasattr(self, 'hint_label'):
            return
        text = self.search_bar.text().strip()
        if text:
            msg = "Enter to run  ·  Esc to close"
        else:
            recent = [r for r in self.query_history.recent(2) if len(r) <= 24]
            if recent:
                msg = "?: all features  ·  ↑: recent  ·  " + "  ·  ".join(recent)
            else:
                msg = "Tab: try example  ·  ?: all features  ·  Esc: close"
        self.hint_label.setText(msg)
        self._sync_copied_button()

    def changeEvent(self, event):
        super().changeEvent(event)
        # The user may have copied something in another app while the bar stayed open.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._sync_copied_button()

    # --- Saving the user's own items ---

    def _sync_copied_button(self):
        """Offer to save copied text on the empty bar. Looks only at whether there is text, not at the text."""
        if not hasattr(self, 'copied_btn'):
            return
        empty_bar = (not self.hint_label.isHidden() and not self.search_bar.text()
                     and self.search_bar.state == CommandState.IDLE)
        self.copied_btn.setVisible(
            empty_bar and win_clipboard.holds_text()
            and not QApplication.clipboard().ownsClipboard()  # our own answer
            and win_clipboard.change_count() != self._saved_clipboard)

    def _fill_bar(self, text):
        self.search_bar.setText(text)
        self.search_bar.setCursorPosition(len(text))
        self.search_bar.setFocus()

    def _on_result_link(self, href):
        action, _, index = href.partition(":")
        if action == "fill":
            self._fill_bar(HELP_EXAMPLES[int(index)])
        elif action == "choice":
            self._pick_choice(int(index))

    def _pick_choice(self, index):
        if index >= len(self._choices):
            return
        choice = self._choices[index]
        self._choices = []
        if isinstance(choice, records.SaveRequest):
            self.start_saving(choice)
        else:
            self.search_bar.setText(choice)
            self.process_command()

    def show_help(self):
        self._preview_timer.stop()
        self._preview_visible = False
        self._choices = []
        self.last_query, self.last_category = "help", "Help"
        self.search_bar.blockSignals(True)
        self.search_bar.clear()
        self.search_bar.blockSignals(False)
        self.result_label.setText(evaluate_help("help")[1])
        self.result_label.verticalScrollBar().setValue(0)
        self.result_label.setVisible(True)
        self.setFixedSize(620, 380)
        self.center_on_screen()

    @staticmethod
    def _choice_links(labels):
        return "".join(f"<br>{n}. <a href='choice:{n - 1}' style='color: #93c5fd;'>{label}</a>"
                       for n, label in enumerate(labels, 1))

    def start_saving(self, request):
        """What was typed can be private, so it never reaches the history, the echo line or feedback."""
        self.last_query, self.last_category = "", "Saving"
        if request.from_clipboard:
            self.save_copied_text(request.name)
        elif not request.kind:
            kinds = (records.SNIPPET, records.FILE, records.COMMAND, records.PASSWORD)
            self.show_result_message(
                "What do you want to save?" + self._choice_links(("Text", "File or folder", "Command", "Password")),
                choices=[records.SaveRequest(kind) for kind in kinds])
        else:
            self._open_save_dialog(request.kind, request.name, request.value)

    def save_copied_text(self, name=""):
        """The only place that reads the clipboard, and only because the user asked."""
        self.last_query, self.last_category = "", "Saving"
        copied = win_clipboard.change_count()
        text = QApplication.clipboard().text()
        if not text.strip():
            self.show_result_message("There is no copied text. Copy some text first, then type <code>save this</code>.")
        elif len(text) > records.MAX_SNIPPET_CHARS:
            self.show_result_message(f"The copied text is too long to save. The limit is {records.MAX_SNIPPET_CHARS:,} characters.")
        elif self._open_save_dialog(records.SNIPPET, name, text):
            self._saved_clipboard = copied

    def _open_save_dialog(self, kind, name="", value="") -> bool:
        from html import escape
        dialog = {
            records.SNIPPET: lambda: SnippetItemEditDialog(name, value, parent=self),
            records.FILE: lambda: ShortcutItemEditDialog(name, value, parent=self),
            records.COMMAND: lambda: CommandItemEditDialog(name, value, parent=self),
            records.PASSWORD: lambda: VaultItemEditDialog(name, parent=self, secret_value=value),
        }[kind]()
        self.search_bar.clear()
        self._hide_live_preview()
        saved = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not saved:
            self.search_bar.setFocus()
            return False
        shown = escape(dialog.saved_name)
        use = {records.FILE: f"Type <code>open {shown}</code> to open it.",
               records.COMMAND: "Run it from <b>Open Records</b>, <b>Commands</b> tab."}.get(
                   kind, f"Type <code>copy {shown}</code> to use it.")
        self.show_result_message(f"Saved <b>{shown}</b>. {use}")
        return True

    def _offer_missing_item(self, user_text) -> bool:
        """'copy email' with no such snippet: offer to add it, at the moment the user wants it."""
        m = re.fullmatch(r"(?:copy|paste)\s+(?:my\s+)?((?:file|path)\s+)?(.+)", user_text, re.I | re.S)
        if not m:
            return False
        from html import escape
        name = m[2].strip()
        kind = records.FILE if m[1] else records.PASSWORD if records.looks_secret(name) else records.SNIPPET
        self.last_category = "Snippets"
        self.show_result_message(f"No {kind} called <b>{escape(name)}</b>." + self._choice_links(("Add it",)),
                                 choices=[records.SaveRequest(kind, name)])
        return True

    def _update_live_preview(self):
        """Show what Enter would do for the current text, without running anything."""
        text = self.search_bar.text().strip()
        panels = ('timer_widget', 'alarm_widget', 'alert_widget', 'conversion_widget', 'translation_widget')
        if any(hasattr(self, p) and getattr(self, p).isVisible() for p in panels):
            return
        preview = None
        if records.parse_save_request(text):
            preview = "<span style='color: #94a3b8;'>Press Enter to save. You can check it first.</span>"
        elif text and len(text) <= 120:
            try:
                is_math, result = evaluate_math(text, execute=False)
            except Exception:
                is_math, result = False, None
            result = str(result or "").strip()
            if result.startswith("Locked Snippet: "):
                result = f"Press Enter to unlock {result[16:].split('|', 1)[0]}"
            elif result.startswith("Copied: "):
                result = result[8:]
            if (is_math and result and len(result) <= 200 and "<" not in result
                    and not result.startswith(("Open ", "Error"))):
                from html import escape
                if result.startswith("Press Enter"):
                    preview = f"<span style='color: #94a3b8;'>{escape(result)}</span>"
                else:
                    preview = (f"<b>{escape(result)}</b> "
                               "<span style='color: #94a3b8; font-size: 12px;'>Enter to copy</span>")
        if preview:
            self.result_label.setText(preview)
            self.result_label.setVisible(True)
            if hasattr(self, 'divider'):
                self.divider.setVisible(True)
            if hasattr(self, 'result_actions_widget'):
                self.result_actions_widget.setVisible(False)
            if not self._preview_visible:
                self._preview_visible = True  # before resizing: the size hook keeps the action buttons hidden
                self.setFixedSize(620, 110)
                self.center_on_screen()
            self._preview_visible = True
        elif self._preview_visible:
            self._hide_live_preview()

    def _hide_live_preview(self):
        self._preview_visible = False
        self.result_label.setVisible(False)
        if hasattr(self, 'divider'):
            self.divider.setVisible(False)
        self.setFixedSize(*BASE_SIZE)
        self.center_on_screen()

    def _cancel_predict_worker(self):
        self._predict_request_id = getattr(self, "_predict_request_id", 0) + 1
        worker = getattr(self, "_predict_worker", None)
        if worker is not None:
            try:
                if worker.isRunning():
                    worker.cancel()
            except RuntimeError:
                pass
            self._predict_worker = None

    def _cleanup_predict_worker(self, worker: QThread):
        _ACTIVE_PREDICT_WORKERS.discard(worker)
        try:
            if getattr(self, "_predict_worker", None) is worker:
                self._predict_worker = None
        except RuntimeError:
            pass

    def _on_predict_worker_finished(self):
        worker = self.sender()
        if worker is not None:
            self._cleanup_predict_worker(worker)

    @staticmethod
    def _infer_category_from_result(user_text: str, result: str) -> str:
        res_lower = result.lower()
        user_lower = user_text.lower()
        if result.startswith(HELP_MARKER):
            return "Help"
        if (
            "Active Windows Startup Applications:" in result
            or result.startswith(("Startup Apps:", "Cleaned ", "Disabled "))
            or "temp directory" in res_lower
            or any(k in res_lower for k in ("startup app", "hkcu registry", "hklm registry", "startup folder", "startup source", "disabling "))
        ):
            return "System Tuning"
        if (
            result.startswith(("Open Timer: ", "Open Alarm: ", "Timer Created: ", "Cancel Timer Name: "))
            or result == "Cancel Timers"
            or (result.startswith("Error:") and ("timer" in res_lower or "alarm" in res_lower))
        ):
            return "Timer"
        if (
            result.startswith("Open Conversion: ")
            or "exchange rate" in res_lower
            or "base must be" in res_lower
            or "base conversion" in res_lower
            or "invalid time format" in res_lower
            or "invalid number for source base" in res_lower
        ):
            return "Unit/Base Conversion"
        if (
            result.startswith("Open Translation: ")
            or "not in offline dict" in res_lower
            or "invalid language pair" in res_lower
        ):
            return "Translation"
        if (
            result.startswith(("Locked Snippet: ", "Copied: "))
            or "multiple items match" in res_lower
            or "no password snippet found" in res_lower
        ):
            return "Snippets"
        if (
            result.startswith(("Copied File: ", "Copied Path: ", "Opened File: ", "Preview only (executable file not launched):"))
            or "last download" in user_lower
            or "downloads directory" in res_lower
            or "downloaded files" in res_lower
            or "file not found at" in res_lower
        ):
            return "File Finder" if "download" in user_lower else "File Shortcut"
        return "Math & Science"

    @staticmethod
    def _is_destructive_tuner_preview(preview: str) -> bool:
        if not preview:
            return False
        preview_lower = str(preview).lower()
        if "active windows startup applications:" in preview_lower or preview_lower.lstrip().startswith("<div"):
            return False
        has_temp_clean = "temp" in preview_lower and any(w in preview_lower for w in ("clean", "delete", "remove"))
        has_disable_startup = "disable" in preview_lower and "startup" in preview_lower
        return has_temp_clean or has_disable_startup

    def process_command(self):
        user_text = self.search_bar.text().strip()
        if not user_text:
            if self.result_label.isVisible():
                self.hide_and_clear()
            return

        self._cancel_predict_worker()
        self._preview_timer.stop()
        self._preview_visible = False

        if user_text.lower() in ("exit", "quit", "close"):
            logger.info("Direct exit command received. Shutting down...")
            try:
                import keyboard
                keyboard.unhook_all()
            except Exception:
                pass
            QApplication.quit()
            return
            
        if user_text.lower() in ("settings", "preferences"):
            self.hide_and_clear()
            self.open_settings()
            return

        if user_text.lower().replace("shut down", "shutdown") in ("cancel shutdown", "abort shutdown", "cancel scheduled shutdown", "shutdown -a", "shutdown /a", "stop shutdown"):
            logger.info("Direct abort shutdown command received.")
            import subprocess
            try:
                subprocess.Popen(["shutdown", "/a"], shell=False)
                self.show_result_message("Scheduled shutdown cancelled successfully!", show_actions=True, auto_hide=False)
            except Exception as e:
                self.show_result_message(f"<span style='color: #ef4444;'>Error:</span> Failed to cancel shutdown: {e}", show_actions=True, auto_hide=False)
            return
        
        save_request = records.parse_save_request(user_text)
        if save_request:
            self.start_saving(save_request)
            return

        self.last_query = user_text
        self.query_history.add(user_text)

        # Preview destructive system tuner commands before executing
        from shellsense.services.system_tuner import evaluate_system_tuner
        is_tuner_preview, tuner_preview = evaluate_system_tuner(user_text, execute=False)
        if is_tuner_preview and self._is_destructive_tuner_preview(tuner_preview):
            self.last_category = "System Tuning"
            confirm_dialog = DestructiveConfirmDialog("System Tuning", tuner_preview, self)
            if confirm_dialog.exec() != QDialog.DialogCode.Accepted:
                self.show_result_message(
                    f"<span style='color: #94a3b8;'>Cancelled:</span> {tuner_preview.replace('Press Enter to ', '')}",
                    show_actions=False,
                    auto_hide=True
                )
                return
        
        # Intercept math calculations, conversions, and translations (single execute=True call)
        is_math, result = evaluate_math(user_text, execute=True)
        if is_math:
            result = str(result or "")
            self.last_category = self._infer_category_from_result(user_text, result)

            if result.startswith(HELP_MARKER):
                self.show_help()
                return
                
            if "Active Windows Startup Applications:" in result:
                self.result_label.setText(result)
                self.result_label.setVisible(True)
                self.setFixedSize(620, 380)
                self.center_on_screen()
                return
                
            if result.startswith("Open Timer: "):
                self.result_label.setVisible(False)
                self.timer_widget.setVisible(True)
                self.timer_val_input.clear()
                self.timer_task_input.clear()
                self.timer_val_input.setStyleSheet("")
                self.setFixedSize(620, 290)
                self.center_on_screen()
                QTimer.singleShot(10, self.timer_val_input.setFocus)
                return
                
            if result.startswith("Open Alarm: "):
                self.result_label.setVisible(False)
                self.alarm_widget.setVisible(True)
                self.prepopulate_alarm_time()
                self.setFixedSize(620, 260)
                self.center_on_screen()
                QTimer.singleShot(10, self.alarm_task_input.setFocus)
                return
                
            if result.startswith("Open Conversion: "):
                category = result[17:].strip()
                self.show_conversion_panel(category)
                return
                
            if result.startswith("Open Translation: "):
                self.show_translation_panel()
                return
                
            if result.startswith("Timer Created: "):
                data = result[15:]
                task, duration_ms_str, time_desc = data.split("|", 2)
                from shellsense.services.timer_service import clamp_duration_ms
                duration_ms = clamp_duration_ms(float(duration_ms_str))
                self.start_background_timer(task, duration_ms, time_desc)
                self.show_result_message(f"Timer set for '{task}' in {time_desc}!", show_actions=True, auto_hide=False)
                return

            if result == "Cancel Timers":
                if hasattr(self, 'active_timers') and self.active_timers:
                    count = len(self.active_timers)
                    for t in self.active_timers:
                        t["timer"].stop()
                        t["timer"].deleteLater()
                    self.active_timers.clear()
                    self.save_active_timers()
                    msg = f"Cancelled all active timers ({count} stopped)."
                else:
                    msg = "No active timers running."
                self.show_result_message(msg, show_actions=True, auto_hide=False)
                return

            if result.startswith("Cancel Timer Name: "):
                target_name = result[19:].strip().lower()
                if not hasattr(self, 'active_timers') or not self.active_timers:
                    msg = "No active timers running."
                else:
                    norm_target = re.sub(r'[^a-z0-9]', '', target_name)
                    matches = []
                    for t in self.active_timers:
                        t_name = t["task"].lower()
                        norm_t_name = re.sub(r'[^a-z0-9]', '', t_name)
                        if target_name in t_name or norm_target in norm_t_name:
                            matches.append(t)
                            
                    if not matches:
                        msg = f"No active timer matches '{target_name}'."
                    elif len(matches) == 1:
                        matched_timer = matches[0]
                        matched_timer["timer"].stop()
                        matched_timer["timer"].deleteLater()
                        self.active_timers.remove(matched_timer)
                        self.save_active_timers()
                        msg = f"Cancelled timer '{matched_timer['task']}'."
                    else:
                        names_str = ", ".join(f"'{t['task']}'" for t in matches)
                        msg = f"Multiple matches found ({names_str}). Please be more specific."
                        
                self.show_result_message(msg, show_actions=True, auto_hide=False)
                return

            if result.startswith("Locked Snippet: "):
                data = result[16:]
                orig_key, enc_val = data.split("|", 1) if "|" in data else (data, "")
                try:
                    dialog = VaultPasswordDialog(orig_key, enc_val, self)
                    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.decrypted_text:
                        clipboard = QApplication.clipboard()
                        if clipboard:
                            clipboard.setText(dialog.decrypted_text)
                        self.show_result_message(f"🔓 Unlocked & copied '{orig_key}' to clipboard!", show_actions=True, auto_hide=False)
                    else:
                        self.show_result_message("<span style='color: #ef4444;'>🔒 Access Denied: Incorrect or cancelled password prompt.</span>", show_actions=True, auto_hide=False)
                except Exception as e:
                    logger.error(f"Error executing VaultPasswordDialog: {e}", exc_info=True)
                    self.show_result_message(f"<span style='color: #ef4444;'>Error unlocking snippet: {e}</span>", show_actions=True, auto_hide=False)
                return

            if result.startswith("Copied: "):
                val = result[8:]
                clipboard = QApplication.clipboard()
                clipboard.setText(val)
                from html import escape
                shown = escape(val if len(val) <= 200 else val[:200] + "…").replace("\n", "<br>")
                self.show_result_message(f"Copied '{shown}' to clipboard!", show_actions=True, auto_hide=False)
                return

            if result.startswith("Copied File: "):
                data = result[13:]
                filepath, key = data.split("|", 1)
                from shellsense.services.file_shortcuts_parser import copy_file_to_clipboard
                try:
                    copy_file_to_clipboard(filepath)
                    msg = f"Copied file '{key}' to clipboard!"
                except Exception as e:
                    msg = f"<span style='color: #ef4444;'>Error copying file: {e}</span>"
                self.show_result_message(msg, show_actions=True, auto_hide=False)
                return

            if result.startswith("Copied Path: "):
                data = result[13:]
                filepath, key = data.split("|", 1)
                clipboard = QApplication.clipboard()
                clipboard.setText(filepath)
                self.show_result_message(f"Copied path '{filepath}' to clipboard!", show_actions=True, auto_hide=False)
                return

            if result.startswith("Opened File: "):
                data = result[13:]
                filepath, key = data.split("|", 1)
                try:
                    os.startfile(filepath)
                    msg = f"Opened file '{key}' successfully!"
                except Exception as e:
                    msg = f"<span style='color: #ef4444;'>Error opening file: {e}</span>"
                self.show_result_message(msg, show_actions=True, auto_hide=False)
                return
                
            if result.startswith("Error:"):
                msg = f"<span style='color: #ef4444;'>{result}</span>"
            else:
                if result.lstrip().startswith("<"):
                    # Rich-text info message (e.g. "Multiple items match"): show it, never copy markup.
                    msg = result
                else:
                    clean_copy = result.split('(')[0].strip() if '(' in result else result.strip()
                    try:
                        clipboard = QApplication.clipboard()
                        if clipboard:
                            clipboard.setText(clean_copy)
                        self.last_math_result = clean_copy
                    except Exception:
                        pass
                    msg = f"<b>{result}</b> <span style='color: #4ade80;'>[Copied to clipboard]</span>"
            self.show_result_message(msg, show_actions=True, auto_hide=False)
            return

        if self._offer_missing_item(user_text):
            return

        # Run ML intent prediction off the GUI thread so lazy model loading never blocks
        req_id = self._predict_request_id
        self.show_result_message("Thinking...", show_actions=False, auto_hide=False)

        worker = BrainPredictWorker(self.brain, user_text, req_id, parent=None)
        self._predict_worker = worker
        _ACTIVE_PREDICT_WORKERS.add(worker)
        worker.prediction_ready.connect(self._on_brain_prediction_ready, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_predict_worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_brain_prediction_ready(self, request_id: int, user_text: str, intent: str, confidence: float):
        if request_id != getattr(self, "_predict_request_id", 0):
            logger.debug(f"Dropping stale brain prediction (request_id={request_id}, current={getattr(self, '_predict_request_id', 0)})")
            return

        self.last_query = user_text
        self.last_category = f"ML Intent: {intent}"
        logger.info(f"Brain predicted intent '{intent}' with confidence {confidence:.2f} for a {len(user_text.split())}-word query")
        
        if intent in ("MODEL_UNAVAILABLE", "NEUTRAL") or confidence < 0.15:
            from html import escape
            from shellsense.services.did_you_mean import suggest_command
            guess = suggest_command(user_text)
            if guess:
                self.show_result_message(
                    f"<span style='color: #fbbf24;'>Not sure what you mean.</span> Did you mean "
                    f"<code>{escape(guess)}</code>?",
                    show_actions=True,
                    auto_hide=False
                )
                return
            self.show_result_message(
                "<span style='color: #fbbf24;'>Not sure what you mean.</span> Try "
                "<code>15 eur to inr</code> · <code>5 feet in cm</code> · <code>20% of 80</code> · "
                "<code>timer 5 min</code>",
                show_actions=True,
                auto_hide=False
            )
            return

        if confidence < 0.35:
            logger.warning(f"Rejected low-confidence match: '{intent}' (confidence: {confidence:.2f} < 0.35)")
            self.show_result_message(
                f"<span style='color: #fbbf24;'>⚠️ Low confidence ({confidence*100:.0f}%):</span> Did you mean <b>{intent.replace('_', ' ').title()}</b>? Please be more specific.",
                show_actions=True,
                auto_hide=False
            )
            return

        if intent == "QUIT_PROGRAM":
            logger.info("Shutting down ShellSense Engine...")
            self._cancel_predict_worker()
            try:
                import keyboard
                keyboard.unhook_all()
            except Exception:
                pass
            QApplication.quit()
            return

        # Hardened confirmation check for destructive intents
        if CommandExecutor.is_destructive(intent):
            action_desc = CommandExecutor.get_destructive_description(intent, user_text)
            confirm_dialog = DestructiveConfirmDialog(intent, action_desc, self)
            if confirm_dialog.exec() != QDialog.DialogCode.Accepted:
                self.show_result_message(
                    f"<span style='color: #94a3b8;'>Action cancelled:</span> {intent.replace('_', ' ').title()}",
                    show_actions=False,
                    auto_hide=True
                )
                return

        # Use the hardened executor service
        success = CommandExecutor.execute(intent, user_text)
        if not success:
            self.show_result_message("<span style='color: #ef4444;'>Error:</span> Command failed to execute", show_actions=True, auto_hide=False)
            return
        
        self.search_bar.blockSignals(True)
        self.search_bar.clear()
        self.search_bar.blockSignals(False)
        self.show_result_message(f"Command executed successfully: {intent}", show_actions=True, auto_hide=False)
    
    def toggle_visibility(self, trigger_source="Hotkey"):
        logger.info(f"{trigger_source} triggered. Toggling visibility.")
        if self.isVisible():
            self._cancel_predict_worker()
            if hasattr(self, 'timer_widget'):
                self.timer_widget.setVisible(False)
            if hasattr(self, 'alarm_widget'):
                self.alarm_widget.setVisible(False)
            if hasattr(self, 'conversion_widget'):
                self.conversion_widget.setVisible(False)
            if hasattr(self, 'translation_widget'):
                self.translation_widget.setVisible(False)
            if hasattr(self, 'alert_widget'):
                self.alert_widget.setVisible(False)
            if hasattr(self, 'feedback_panel'):
                self._reset_feedback()
            self.hide()
            if hasattr(self, 'placeholder_timer'):
                self.placeholder_timer.stop()
            if hasattr(self, 'typing_timer'):
                self.typing_timer.stop()
            logger.info("Window hidden.")
        else:
            self.show_bar(trigger_source)

    def show_bar(self, trigger_source="Icon"):
        """Open the bar, or bring it forward with its contents untouched when it is already open."""
        logger.info(f"{trigger_source} asked for the bar.")
        welcome = getattr(self, "_welcome", None)
        if welcome is not None and welcome.isVisible():
            welcome.reject()
        if not self.isVisible():
            self.search_bar.blockSignals(True)
            self.search_bar.clear()
            self.search_bar.blockSignals(False)
            self.last_math_result = None
            self._choices = []
            self.result_label.setVisible(False)
            if hasattr(self, 'result_actions_widget'):
                self.result_actions_widget.setVisible(False)
            if hasattr(self, 'timer_widget'):
                self.timer_widget.setVisible(False)
            if hasattr(self, 'alarm_widget'):
                self.alarm_widget.setVisible(False)
            if hasattr(self, 'conversion_widget'):
                self.conversion_widget.setVisible(False)
            if hasattr(self, 'translation_widget'):
                self.translation_widget.setVisible(False)
            if hasattr(self, 'alert_widget'):
                self.alert_widget.setVisible(False)
            if hasattr(self, 'feedback_panel'):
                self._reset_feedback()
            # Setup placeholder rotation from cached pool
            if not hasattr(self, 'suggestion_pool') or not self.suggestion_pool:
                self.refresh_suggestion_pool()
                
            if not hasattr(self, 'typing_timer'):
                self.typing_timer = QTimer(self)
                self.typing_timer.timeout.connect(self.type_next_char)
                self.current_suggestion = ""
                self.typing_index = 0
                
            self.update_placeholder_suggestion()
            self.placeholder_timer.start(5000)

            self._refresh_hint()
            self.setFixedSize(*BASE_SIZE)
            self.show()

        self.raise_()
        self.activateWindow()

        # Force active focus on Windows, bypassing background focus-stealing rules
        try:
            import ctypes
            hwnd_foreground = ctypes.windll.user32.GetForegroundWindow()
            hwnd_our = int(self.winId())
            if hwnd_foreground and hwnd_foreground != hwnd_our:
                thread_foreground = ctypes.windll.user32.GetWindowThreadProcessId(hwnd_foreground, None)
                thread_our = ctypes.windll.kernel32.GetCurrentThreadId()
                if thread_foreground and thread_foreground != thread_our:
                    ctypes.windll.user32.AttachThreadInput(thread_foreground, thread_our, True)
                    ctypes.windll.user32.SetForegroundWindow(hwnd_our)
                    ctypes.windll.user32.SetFocus(hwnd_our)
                    ctypes.windll.user32.AttachThreadInput(thread_foreground, thread_our, False)
                else:
                    ctypes.windll.user32.SetForegroundWindow(hwnd_our)
                    ctypes.windll.user32.SetFocus(hwnd_our)
        except Exception as e:
            logger.error(f"Error forcing window focus: {e}")

        QTimer.singleShot(10, self.search_bar.setFocus)
        logger.info("Window shown and focused.")

    def update_placeholder_suggestion(self):
        if hasattr(self, 'suggestion_pool') and self.suggestion_pool:
            if hasattr(self, 'typing_timer'):
                self.typing_timer.stop()
            self.current_suggestion = self.suggestion_pool[self.suggestion_index]
            self.suggestion_index = (self.suggestion_index + 1) % len(self.suggestion_pool)
            self.typing_index = 0
            # Shown whole at once: a typing animation delays reading the example and distracts.
            if not getattr(self, '_results_visible', False):
                self.search_bar.setPlaceholderText(self.current_suggestion)

    def type_next_char(self):
        if self.typing_index < len(self.current_suggestion):
            self.typing_index += 1
            self.search_bar.setPlaceholderText(self.current_suggestion[:self.typing_index])
        else:
            self.typing_timer.stop()

    def hideEvent(self, event):
        if hasattr(self, 'placeholder_timer'):
            self.placeholder_timer.stop()
        if hasattr(self, 'typing_timer'):
            self.typing_timer.stop()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        # Keys go to the inner field; it consumes Tab and digits, so they never reach search_bar itself.
        if (event.type() == QEvent.Type.KeyPress and watched in (self.search_bar, self.search_bar.input_field)
                and self.search_bar.state == CommandState.IDLE):
            if event.text() == "?" and self.search_bar.text() == "":
                self.show_help()
                return True
            if event.key() == Qt.Key.Key_Tab:
                if self.search_bar.text() == "":
                    placeholder = self.search_bar.placeholderText()
                    if placeholder and placeholder != TokenizedBar.DEFAULT_PLACEHOLDER:
                        self.search_bar.setText(placeholder)
                    return True
            choices = getattr(self, '_choices', [])
            if choices and self.search_bar.text() == "" and Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_9:
                index = event.key() - Qt.Key.Key_1
                if index < len(choices):
                    self._pick_choice(index)
                    return True
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                # Shell-style history recall; only when the bar is empty or already browsing history.
                current = self.search_bar.text()
                if current == "" or current == self._history_shown:
                    recalled = (
                        self.query_history.previous()
                        if event.key() == Qt.Key.Key_Up
                        else self.query_history.next()
                    )
                    if recalled is not None:
                        self._history_shown = recalled
                        self.search_bar.setText(recalled)
                    return True

        if (event.type() == QEvent.Type.KeyPress and watched in getattr(self, 'rating_buttons', ())
                and Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_5):
            self.set_feedback_rating(event.key() - Qt.Key.Key_0)
            return True

        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            if (
                QApplication.activeModalWidget() is None
                and isinstance(watched, QWidget)
                and watched.window() is self
            ):
                logger.info("Global Escape key intercepted. Hiding search bar window.")
                self.hide_and_clear()
                return True
                
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            logger.info("Escape key pressed. Hiding search bar window.")
            self.hide_and_clear()
        else:
            super().keyPressEvent(event)

def main():
    try:
        # Enforce single-instance lock early to prevent duplicate tray icons/processes
        from shellsense.core.single_instance import ensure_single_instance, on_show_request, started_in_background
        if not ensure_single_instance():
            logger.warning("Another instance of ShellSense is already running. Exiting.")
            sys.exit(0)

        # Let Python handle Ctrl+C
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        
        app = QApplication(sys.argv)
        logger.info("Application instance created.")
        app.setQuitOnLastWindowClosed(False)
        
        window = ShellSenseUI()

        from shellsense.core.config import USER_DIR
        from shellsense.core.preferences import get_pref
        # user_info.json was written by the old sign-up form, so its owner already knows the app.
        if not get_pref("welcomed") and not os.path.exists(os.path.join(USER_DIR, "user_info.json")):
            window.show_welcome()
        elif not started_in_background():
            window.show_bar("Launch")
        on_show_request(window.signaler.show_requested.emit)

        from shellsense.core import startup
        startup.upgrade_run_value()

        logger.info("Starting Event Loop...")
        result = app.exec()
        logger.info(f"Event Loop Exited with code: {result}")
        sys.exit(result)
    except Exception as e:
        import traceback
        error_msg = f"Unhandled exception in main: {e}\n{traceback.format_exc()}"
        print(error_msg)
        if 'logger' in globals():
            logger.critical(error_msg)
        else:
            with open("startup_crash.log", "a") as f:
                f.write(error_msg + "\n")

if __name__ == "__main__":
    main()