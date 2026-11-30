import math
import re
from typing import Any, Dict, List
from shellsense.core.logger import logger
from shellsense.services.phrasing import normalize_timer

MIN_DURATION_MS = 1000
MAX_DURATION_MS = 24 * 60 * 60 * 1000  # 24h in ms (safely below int32 max)

_UNIT_MULTIPLIERS = {
    'second': 1000,
    'sec': 1000,
    's': 1000,
    'minute': 60 * 1000,
    'min': 60 * 1000,
    'm': 60 * 1000,
    'hour': 3600 * 1000,
    'hr': 3600 * 1000,
    'h': 3600 * 1000,
}

_UNIT_CANONICAL = {
    'second': 'second',
    'sec': 'second',
    's': 'second',
    'minute': 'minute',
    'min': 'minute',
    'm': 'minute',
    'hour': 'hour',
    'hr': 'hour',
    'h': 'hour',
}


def _normalize_unit(unit: str) -> str:
    if not isinstance(unit, str):
        raise ValueError("Time unit must be a string")
    u = unit.lower().strip()
    if u in _UNIT_CANONICAL:
        return _UNIT_CANONICAL[u]
    u_singular = u.rstrip('s')
    if u_singular in _UNIT_CANONICAL:
        return _UNIT_CANONICAL[u_singular]
    raise ValueError(f"Unsupported time unit: {unit}")


def clamp_duration_ms(duration_ms: float) -> int:
    """Clamps a duration in milliseconds to [1s, 24h] so QTimer never overflows int32."""
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)):
        raise ValueError("Duration must be numeric")
    val = float(duration_ms)
    if math.isnan(val):
        raise ValueError("Duration cannot be NaN")
    if val == float('inf') or val >= MAX_DURATION_MS:
        return MAX_DURATION_MS
    if val == float('-inf') or val <= MIN_DURATION_MS:
        return MIN_DURATION_MS
    return int(round(val))


def validate_persisted_timers(data: Any) -> List[Dict[str, Any]]:
    """
    Validates persisted timer records loaded from disk.
    Expects a list of dicts with non-empty str 'task', finite numeric 'end_time' > 0,
    and optional str 'time_desc'. Drops malformed entries without crashing.
    """
    if not isinstance(data, list):
        logger.warning(f"Invalid persisted timers root shape: expected list, got {type(data).__name__}")
        return []

    valid: List[Dict[str, Any]] = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            logger.warning(f"Skipping malformed timer entry at index {idx}: expected dict")
            continue
        task = item.get("task")
        end_time = item.get("end_time")
        time_desc = item.get("time_desc", "")

        if not isinstance(task, str) or not task.strip():
            logger.warning(f"Skipping timer entry at index {idx}: invalid task")
            continue
        if isinstance(end_time, bool) or not isinstance(end_time, (int, float)) or not math.isfinite(float(end_time)) or end_time <= 0:
            logger.warning(f"Skipping timer entry '{task}' at index {idx}: invalid end_time")
            continue
        if time_desc is None:
            time_desc = ""
        elif not isinstance(time_desc, str):
            logger.warning(f"Skipping timer entry '{task}' at index {idx}: invalid time_desc")
            continue

        valid.append({
            "task": task.strip(),
            "end_time": float(end_time),
            "time_desc": time_desc,
        })
    return valid


def _build_timer_response(task: str, value: float, raw_unit: str, execute: bool):
    if not math.isfinite(value):
        return True, "Error: Timer duration must be a finite number."
    if value <= 0:
        return True, "Error: Timer duration must be greater than zero."

    norm_unit = _normalize_unit(raw_unit)
    multiplier = _UNIT_MULTIPLIERS[norm_unit]
    raw_ms = value * multiplier
    duration_ms = clamp_duration_ms(raw_ms)

    if raw_ms < MIN_DURATION_MS:
        time_desc = "1 second"
    elif raw_ms > MAX_DURATION_MS:
        time_desc = "24 hours"
    else:
        time_desc = f"{value} {norm_unit}" + ("s" if value != 1 else "")

    task_clean = task.replace("|", "-").strip() or "Timer"
    task_label = task_clean.capitalize()

    if not execute:
        return True, f"Press Enter to set timer '{task_label}' for {time_desc}"
    return True, f"Timer Created: {task_label}|{duration_ms}|{time_desc}"


def evaluate_timer(query: str, execute: bool = False):
    if not isinstance(query, str) or not query.strip():
        return False, None

    q = query.lower().strip()
    
    # Help formats check / pane triggers
    if q in ('timer', 'timers', 'set timer', 'set a timer', 'timer pane'):
        if not execute:
            return True, "Press Enter to open timer"
        return True, "Open Timer: timer"
        
    if q in ('alarm', 'alarms', 'set alarm', 'set a alarm', 'set an alarm', 'alarm pane'):
        if not execute:
            return True, "Press Enter to open alarm"
        return True, "Open Alarm: alarm"

    # Cancellation checks
    if re.fullmatch(r'(?:please\s+)?(?:cancel|stop|clear|delete|remove|kill|end)\s+(?:all\s+|the\s+|my\s+|every\s+)?(?:active\s+|running\s+)?timers?', q):
        if not execute:
            return True, "Press Enter to cancel all timers"
        return True, "Cancel Timers"
        
    if q.startswith("cancel timer ") or q.startswith("stop timer ") or q.startswith("clear timer "):
        if q.startswith("cancel timer "):
            task_query = q[13:]
        elif q.startswith("stop timer "):
            task_query = q[11:]
        else:
            task_query = q[12:]
        task_query = task_query.strip()
        if task_query:
            if not execute:
                return True, f"Press Enter to cancel timer '{task_query}'"
            return True, f"Cancel Timer Name: {task_query}"

    # Everyday phrasings ("remind me in 5 min", "set a 10 minute timer", "timer 1h 30m") -> canonical form
    canon = normalize_timer(q)
    if canon == "alarm":
        if not execute:
            return True, "Press Enter to open alarm"
        return True, "Open Alarm: alarm"
    if canon:
        q = canon

    unit_pat = r'((?:second|sec|minute|min|hour|hr)s?|s|m|h)'

    # Pattern 1: (remind me to |set [a/an/the] timer to |timer to ) [task] (in |after ) [time] [unit]
    # e.g., set a timer to sleep after 10 minutes
    match1 = re.match(
        rf'^(?:remind\s+me\s+to|set\s+(?:a\s+|an\s+|the\s+)?timer\s+to|timer\s+to)\s+(.+?)\s+(?:in|after)\s+(-?\d+(?:\.\d+)?)\s*{unit_pat}$',
        q
    )
    if match1:
        task = match1.group(1).strip()
        value = float(match1.group(2))
        unit = match1.group(3)
        return _build_timer_response(task, value, unit, execute)

    # Pattern 2: (set [a/an/the] timer for |timer for ) [time] to [task]
    # e.g., set a timer for 10 minutes to eat
    match2 = re.match(
        rf'^(?:set\s+(?:a\s+|an\s+|the\s+)?timer\s+for|timer\s+for)\s+(-?\d+(?:\.\d+)?)\s*{unit_pat}\s+to\s+(.+?)$',
        q
    )
    if match2:
        value = float(match2.group(1))
        unit = match2.group(2)
        task = match2.group(3).strip()
        return _build_timer_response(task, value, unit, execute)

    # Pattern 3: (set [a/an/the] timer for |timer for ) [time]
    # e.g., set a timer for 10 minutes
    match3 = re.match(
        rf'^(?:set\s+(?:a\s+|an\s+|the\s+)?timer\s+for|timer\s+for)\s+(-?\d+(?:\.\d+)?)\s*{unit_pat}$',
        q
    )
    if match3:
        value = float(match3.group(1))
        unit = match3.group(2)
        return _build_timer_response("Timer", value, unit, execute)

    # Pattern 4: timer [time] [to] [task]
    # e.g., timer 10 minutes to eat, timer 1 min coffee
    match4 = re.match(
        rf'^timer\s+(-?\d+(?:\.\d+)?)\s*{unit_pat}\s+(?:to\s+)?([a-z].*?)$',
        q
    )
    if match4:
        value = float(match4.group(1))
        unit = match4.group(2)
        task = match4.group(3).strip()
        return _build_timer_response(task, value, unit, execute)

    # Pattern 5: timer [time]
    # e.g., timer 10 minutes
    match5 = re.match(
        rf'^timer\s+(-?\d+(?:\.\d+)?)(?:\s*{unit_pat})?$',
        q
    )
    if match5:
        value = float(match5.group(1))
        unit = match5.group(2) if match5.group(2) else "minute"
        return _build_timer_response("Timer", value, unit, execute)

    # Pattern 6: (remind me to |set [a/an/the] timer to |timer to ) [task] (in |after ) [time] (default unit: minutes)
    # e.g., set a timer to sleep after 10
    match6 = re.match(
        r'^(?:remind\s+me\s+to|set\s+(?:a\s+|an\s+|the\s+)?timer\s+to|timer\s+to)\s+(.+?)\s+(?:in|after)\s+(-?\d+(?:\.\d+)?)$',
        q
    )
    if match6:
        task = match6.group(1).strip()
        value = float(match6.group(2))
        return _build_timer_response(task, value, "minute", execute)

    # Reject nonsense timer / alarm inputs explicitly
    if re.match(r'^(?:timer|set\s+(?:a\s+|an\s+|the\s+)?timer|remind\s+me\s+to)\b', q):
        if re.search(r'(?:^|\s)-\d+', q):
            return True, "Error: Timer duration must be greater than zero."
        return True, "Error: Invalid timer input. Example: 'timer 5 minutes' or 'timer 10m to stretch'."

    if re.match(r'^(?:alarm|set\s+(?:a\s+|an\s+)?alarm)\b', q):
        return True, "Error: Invalid alarm command. Type 'alarm' to open the alarm panel."

    return False, None

def calculate_ms(value: float, unit: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Duration value must be numeric")
    norm_unit = _normalize_unit(unit)
    multiplier = _UNIT_MULTIPLIERS[norm_unit]
    val = float(value)
    if math.isnan(val):
        raise ValueError("Duration cannot be NaN")
    return clamp_duration_ms(val * multiplier)
