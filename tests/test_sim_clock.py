"""In-world clock: Day X in Year 2XXX from stored dates."""

from datetime import date

from backend.sim_clock import clock_fields, clock_from_date, date_from_year_day, day_of_year, format_sim_clock


def test_day_one_is_january_first_of_the_year():
    assert day_of_year(date(2000, 1, 1)) == 1
    assert day_of_year(date(2000, 4, 1)) == 92
    assert date_from_year_day(2000, 92) == date(2000, 4, 1)


def test_format_is_day_x_comma_year():
    assert format_sim_clock(1, 2000) == "Day 1, 2000"
    assert format_sim_clock(47, 2006) == "Day 47, 2006"
    assert format_sim_clock(None, 2001) == "2001"


def test_clock_fields_for_game_payload():
    fields = clock_fields(date(2006, 2, 1), 2006)
    assert fields["day"] == 32
    assert fields["year"] == 2006
    assert fields["display_day"] == "Day 32, 2006"


def test_long_season_date_does_not_advance_display_year():
    """SIM-511: a season can run past calendar Dec 31 without becoming Year+1."""
    on_date = date(2001, 1, 1)

    assert day_of_year(on_date, 2000) == 367
    assert clock_from_date(on_date, 2000) == (367, 2000)

    fields = clock_fields(on_date, 2000, fallback_day=1)
    assert fields == {
        "day": 367,
        "year": 2000,
        "display_day": "Day 367, 2000",
    }


def test_long_season_continue_past_leap_year_end():
    """The day counter must not wrap when a season runs into a leap year."""
    assert clock_from_date(date(2001, 1, 1), 2000) == (367, 2000)
    assert clock_from_date(date(2001, 12, 31), 2000) == (731, 2000)


def test_no_explicit_season_preserves_stored_date_year():
    assert clock_from_date(date(2006, 2, 1)) == (32, 2006)