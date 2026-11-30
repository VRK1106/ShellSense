import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellsense.services.math_parser import evaluate_math  # noqa: E402


def test_today_shows_weekday_and_year():
    ok, res = evaluate_math("today")
    assert ok and str(datetime.date.today().year) in res


def test_days_until_and_since():
    d = datetime.date.today() + datetime.timedelta(days=10)
    assert evaluate_math(f"days until {d.isoformat()}") == (True, "10 days to go")
    p = datetime.date.today() - datetime.timedelta(days=1)
    assert evaluate_math(f"days since {p.isoformat()}") == (True, "1 day ago")


def test_bad_date_is_friendly():
    ok, res = evaluate_math("days until 2027-13-45")
    assert ok and "Invalid" in res


def test_time_in_city_and_unknown_city():
    ok, res = evaluate_math("time in tokyo")
    assert ok and "Tokyo" in res
    assert evaluate_math("time in atlantis") == (False, None)


def test_round_with_two_args():
    assert evaluate_math("round(2.567,2)") == (True, "2.57")


def test_tip_rounds_to_cents():
    assert evaluate_math("tip 18% on 54.20") == (True, "9.76")
    assert evaluate_math("18% tip on 54.20") == (True, "9.76")


def test_stale_rates_are_labelled(monkeypatch):
    from shellsense.services import conversion_parser as cp
    monkeypatch.setattr(cp.os.path, "getmtime", lambda p: 0)
    ok, res = evaluate_math("100 usd to inr")
    assert ok and "rates from 1970" in res


@pytest.mark.parametrize("q,task", [
    ("timer 1 min coffee", "Coffee"),
    ("timer 10 minutes to eat", "Eat"),
])
def test_timer_task_with_or_without_to(q, task):
    ok, res = evaluate_math(q)
    assert ok and f"'{task}'" in res and "Error" not in res


def test_timer_plain_still_works():
    assert evaluate_math("timer 5 min") == (True, "Press Enter to set timer 'Timer' for 5.0 minutes")


def test_bare_open_is_not_a_snippet():
    assert evaluate_math("open") == (False, None)
