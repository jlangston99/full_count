"""GAC identity: abbreviation is always GAC, never a youth age band."""

from types import SimpleNamespace

from backend.creation import _normalize_gac_payload
from backend.sim.berth_backfill import qualifying_tiebreaker_stage_name


def test_gac_payload_forces_abbreviation_even_when_u18() -> None:
    normalized = _normalize_gac_payload(
        {
            "name": "Global Assembly of Champions",
            "type": "gac",
            "abbreviation": "U18",
        }
    )
    assert normalized["abbreviation"] == "GAC"
    assert normalized["type"] == "gac"


def test_gac_payload_fills_empty_abbreviation() -> None:
    normalized = _normalize_gac_payload({"name": "Global Assembly of Champions", "type": "gac"})
    assert normalized["abbreviation"] == "GAC"


def test_qualifying_stage_title_uses_abbreviation() -> None:
    """Stage 0 was named U18 Qualifying Tiebreaker because GAC.abbreviation was U18."""
    assert (
        qualifying_tiebreaker_stage_name(SimpleNamespace(abbreviation="U18", name="Global Assembly of Champions"))
        == "U18 Qualifying Tiebreaker"
    )
    assert (
        qualifying_tiebreaker_stage_name(SimpleNamespace(abbreviation="GAC", name="Global Assembly of Champions"))
        == "GAC Qualifying Tiebreaker"
    )
