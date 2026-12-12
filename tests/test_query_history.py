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
