"""Simple park scalar: rate stats move, counting stats do not."""

from backend.park_adjustment import apply_park_adjustment, altitude_index, park_scalar_for_ballpark


class _Park:
    def __init__(self, **factors: int) -> None:
        self.hr_factor = factors.get("hr", 100)
        self.double_factor = factors.get("double", 100)
        self.triple_factor = factors.get("triple", 100)
        self.single_factor = factors.get("single", 100)
        self.contact_factor = factors.get("contact", 100)
        self.altitude_ft = factors.get("altitude_ft", 0)


def test_neutral_park_scalar_is_one() -> None:
    assert park_scalar_for_ballpark(None) == 1.0
    assert park_scalar_for_ballpark(_Park()) == 1.0


def test_altitude_index_and_rate_adjustment() -> None:
    assert altitude_index(0) == 100
    assert altitude_index(4000) == 120
    assert altitude_index(None) == 100
    hitter_park = _Park(hr=140, double=120, triple=110, single=105, contact=108, altitude_ft=4000)
    scalar = park_scalar_for_ballpark(hitter_park)
    assert scalar > 1.0
    row = {
        "ops": 1.0,
        "avg": 0.300,
        "hr": 40,
        "hits": 150,
        "so": 80,
        "era": 4.50,
        "ops_plus": 125,
        "era_plus": 100,
        "park_scalar": scalar,
    }
    apply_park_adjustment(row)
    assert row["hr"] == 40
    assert row["hits"] == 150
    assert row["so"] == 80
    assert row["ops"] < 1.0
    assert row["era"] < 4.50
    assert row["ops_plus"] < 125
    assert row["era_plus"] > 100
