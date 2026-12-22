import subprocess
import re
import shlex
import logging
from shellsense.core.config import SAFE_COMMANDS

logger = logging.getLogger(__name__)

_CMD_BUILTINS = frozenset({
    "assoc", "break", "call", "cd", "chdir", "cls", "color", "copy",
    "date", "del", "dir", "echo", "endlocal", "erase", "exit", "for",
    "ftype", "goto", "if", "md", "mkdir", "mklink", "move", "path",
    "pause", "popd", "prompt", "pushd", "rd", "rem", "ren", "rename",
    "rmdir", "set", "setlocal", "shift", "start", "time", "title",
    "type", "ver", "verify", "vol",
})
_SHELL_OPERATORS = ("&", "&&", "||", "|", ">", ">>", "<")

class CommandExecutor:
    DESTRUCTIVE_INTENTS = {
        "POWER_OFF": "Shut down your computer immediately",
        "RESTART": "Restart your computer immediately",
        "PROCESS_KILL": "Terminate running process",
        "POWER_OFF_TIMER": "Shut down your computer later",
        "SHUTDOWN_TIMER": "Shut down your computer later",
    }

    @staticmethod
    def shutdown_delay_seconds(user_text: str):
        """Delay named in a scheduled-shutdown request, or None when there is none we understand."""
        text = user_text.lower()
        # "at 10 pm" or "22:30" is a clock time; reading it as 10 minutes would be wrong.
        if re.search(r'\d\s*(?:[ap]\.?m\b|:|o\'?clock)|\bat\s+\d', text):
            return None
        nums = re.findall(r'\d+', text)
        if not nums:
            return None
        value = int(nums[0])
        if "hour" in text or "hr" in text:
            value *= 3600
        elif "sec" not in text:
            value *= 60
        return value if value <= 2592000 else None  # 30 days

    @classmethod
    def is_destructive(cls, intent: str) -> bool:
        """Checks if an intent performs a destructive or disruptive system action."""
        return intent in cls.DESTRUCTIVE_INTENTS

    @classmethod
    def get_destructive_description(cls, intent: str, user_text: str = "") -> str:
        """Returns a user-friendly description of what the destructive command will do."""
        if intent == "PROCESS_KILL":
            nums = re.findall(r'\d+', user_text)
            pid = nums[0] if nums else "specified"
            return f"Force kill process PID {pid}"
        if intent in ("POWER_OFF_TIMER", "SHUTDOWN_TIMER"):
            seconds = cls.shutdown_delay_seconds(user_text)
            if seconds is None:
                return "Schedule a shutdown (no delay found; say for example 'shutdown in 30 minutes')"
            hours, rest = divmod(seconds, 3600)
            parts = [(hours, "hour"), (rest // 60, "minute"), (rest % 60, "second")]
            delay = " ".join(f"{n} {unit}{'s' if n != 1 else ''}" for n, unit in parts if n) or "0 seconds"
            return f"Shut down your computer in {delay}"
        return cls.DESTRUCTIVE_INTENTS.get(intent, intent.replace('_', ' ').title())

    @staticmethod
    def _normalize_command(raw_cmd) -> list[str]:
        """Normalises a str or list command into an argv list; wraps cmd builtins with ['cmd', '/c', ...]."""
        has_shell_op = False
        if isinstance(raw_cmd, str):
            stripped = raw_cmd.strip()
            if not stripped:
                return []
            raw_tokens = shlex.split(stripped, posix=False)
            tokens: list[str] = []
            for tok in raw_tokens:
                if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                    tokens.append(tok[1:-1])
                else:
                    if any(op in tok for op in ("&", "|", ">", "<")):
                        has_shell_op = True
                    tokens.append(tok)
        elif isinstance(raw_cmd, (list, tuple)):
            tokens = [str(x) for x in raw_cmd if x is not None and str(x) != ""]
            has_shell_op = any(tok in _SHELL_OPERATORS for tok in tokens)
        else:
            return []

        if not tokens:
            return []

        first_lower = tokens[0].lower()
        already_cmd = first_lower in ("cmd", "cmd.exe") or first_lower.endswith("\\cmd.exe")
        if not already_cmd and (first_lower in _CMD_BUILTINS or has_shell_op):
            return ["cmd", "/c", *tokens]
        return tokens

    @staticmethod
    def execute(intent: str, user_text: str = ""):
        """
        Executes the command associated with an intent safely.
        """
        if intent not in SAFE_COMMANDS or SAFE_COMMANDS[intent] is None:
            logger.warning(f"Intent '{intent}' has no executable command mapping.")
            return False

        try:
            cmd_template = CommandExecutor._normalize_command(SAFE_COMMANDS[intent])
        except ValueError as e:
            logger.error(f"Invalid command syntax for intent '{intent}': {e}")
            return False

        if not cmd_template:
            logger.warning(f"Intent '{intent}' resolved to an empty command.")
            return False
        
        try:
            # Handle specialized logic for certain intents
            if intent in ("POWER_OFF_TIMER", "SHUTDOWN_TIMER"):
                seconds = CommandExecutor.shutdown_delay_seconds(user_text)
                if seconds is None:
                    logger.error("Timer intent detected but no usable delay found in user text.")
                    return False
                cmd_template = [x.replace("{s}", str(seconds)) for x in cmd_template]
            
            elif intent == "PROCESS_KILL":
                nums = re.findall(r'\d+', user_text)
                if nums:
                    # Replace placeholder {pid} with actual PID
                    pid = int(nums[0])
                    if pid <= 0 or pid > 4194304:
                        logger.error(f"Invalid PID: {pid}")
                        return False
                    cmd_template = [x.replace("{pid}", str(pid)) if "{pid}" in x else x for x in cmd_template]
                else:
                    logger.error("Process kill intent detected but no PID found.")
                    return False

            # Execute with shell=False for security (prevent injection)
            logger.info(f"Executing hardened command: {cmd_template}")
            
            process = subprocess.Popen(cmd_template, shell=False)
            # Short wait to see if it crashed immediately
            try:
                if process.poll() is not None and process.returncode != 0:
                    logger.error(f"Command failed immediately with code {process.returncode}")
                    return False
            except Exception as poll_err:
                logger.warning(f"Error polling process status: {poll_err}")
            return True

        except Exception as e:
            logger.exception(f"Failed to execute command for intent '{intent}': {e}")
            return False
