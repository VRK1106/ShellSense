"""In-memory recall of recent palette queries (shell-style Up/Down navigation)."""


class QueryHistory:
    def __init__(self, limit: int = 50):
        self._limit = limit
        self._items: list[str] = []
        self._cursor = 0  # == len(items) means "not browsing"

    def add(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if text in self._items:
            self._items.remove(text)
        self._items.append(text)
        del self._items[: -self._limit]
        self._cursor = len(self._items)

    def reset(self) -> None:
        self._cursor = len(self._items)

    def recent(self, n: int) -> list[str]:
        """Newest-first copy of the last n entries; does not move the browse cursor."""
        return self._items[::-1][: max(0, n)]

    def previous(self) -> str | None:
        """Older entry, or None when history is empty. Stays on the oldest at the end."""
        if not self._items:
            return None
        self._cursor = max(0, self._cursor - 1)
        return self._items[self._cursor]

    def next(self) -> str | None:
        """Newer entry; "" once past the newest; None when not browsing."""
        if self._cursor >= len(self._items):
            return None
        self._cursor += 1
        return "" if self._cursor >= len(self._items) else self._items[self._cursor]
