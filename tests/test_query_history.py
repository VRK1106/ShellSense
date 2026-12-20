from shellsense.core.query_history import QueryHistory


def test_empty_history_returns_none():
    h = QueryHistory()
    assert h.previous() is None
    assert h.next() is None


def test_up_down_navigation():
    h = QueryHistory()
    for q in ("a", "b", "c"):
        h.add(q)
    assert h.previous() == "c"
    assert h.previous() == "b"
    assert h.previous() == "a"
    assert h.previous() == "a"  # stays on oldest
    assert h.next() == "b"
    assert h.next() == "c"
    assert h.next() == ""  # past newest clears the bar
    assert h.next() is None


def test_duplicates_move_to_newest_and_blank_ignored():
    h = QueryHistory()
    h.add("a"); h.add("b"); h.add("a"); h.add("   ")
    assert h.previous() == "a"
    assert h.previous() == "b"


def test_limit_drops_oldest():
    h = QueryHistory(limit=2)
    for q in ("a", "b", "c"):
        h.add(q)
    assert h.previous() == "c"
    assert h.previous() == "b"
    assert h.previous() == "b"


def test_recent_returns_newest_first_without_moving_cursor():
    h = QueryHistory()
    for q in ("a", "b", "c", "d"):
        h.add(q)
    assert h.recent(3) == ["d", "c", "b"]
    assert h.recent(0) == []
    assert QueryHistory().recent(3) == []
    assert h.previous() == "d"  # cursor untouched by recent()
