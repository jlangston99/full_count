"""Player trophy case playing-time helper — no live save writes."""

from types import SimpleNamespace

from backend.team_profile import _stats_played


def test_stats_played_ignores_placeholder_rows() -> None:
    assert _stats_played(SimpleNamespace(games=0, pa=0, gs=0, ip=0)) is False
    assert _stats_played(SimpleNamespace(games=0, pa=0, gs=0, ip=0.0)) is False


def test_stats_played_accepts_games_pa_or_ip() -> None:
    assert _stats_played(SimpleNamespace(games=1, pa=0, gs=0, ip=0)) is True
    assert _stats_played(SimpleNamespace(games=0, pa=12, gs=0, ip=0)) is True
    assert _stats_played(SimpleNamespace(games=0, pa=0, gs=1, ip=0)) is True
    assert _stats_played(SimpleNamespace(games=0, pa=0, gs=0, ip=1.1)) is True
