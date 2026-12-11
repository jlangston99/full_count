"""SQLite bind-variable helpers.

SQLite refuses a statement once it has more than about 999 bound parameters
(``too many SQL variables``). Any ``column IN (...)`` built from a player or
game id list has to stay under that cap.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

SQLITE_IN_CHUNK = 500


def iter_id_chunks(ids: Iterable[int], chunk_size: int = SQLITE_IN_CHUNK) -> Iterator[list[int]]:
    """Yield ``ids`` in lists no larger than SQLite's variable limit."""
    seq = list(ids)
    if chunk_size < 1:
        chunk_size = SQLITE_IN_CHUNK
    for start in range(0, len(seq), chunk_size):
        yield seq[start : start + chunk_size]
