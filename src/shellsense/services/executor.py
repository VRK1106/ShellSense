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
    }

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
                nums = re.findall(r'\d+', user_text)
                if nums:
                    val = int(nums[0])
                    if val < 0 or val > 2592000: # 30 days
                        logger.error(f"Timer value {val} out of range.")
                        return False
                    lower_text = user_text.lower()
                    # If user specifies hours, multiply by 3600; otherwise assume minutes and multiply by 60
                    if "hour" in lower_text or "hr" in lower_text:
                        seconds = str(val * 3600)
                    elif "sec" in lower_text:
                        seconds = str(val)
                    else:
                        seconds = str(val * 60)
                    cmd_template = [x.replace("{s}", seconds) if "{s}" in x else x for x in cmd_template]
                else:
                    logger.error("Timer intent detected but no duration found in user text.")
                    return False
            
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
