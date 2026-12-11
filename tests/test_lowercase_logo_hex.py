"""Tests for scripts/lowercase_logo_hex.py hex casing normalization."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from backend.logo_utils import parse_logo_filename
from scripts.lowercase_logo_hex import build_rename_plan, lowercase_hex_in_stem


def test_lowercase_hex_in_stem_only_touches_hex_groups():
    assert (
        lowercase_hex_in_stem("sydney_blue_sox_0E2443_5CB1E3")
        == "sydney_blue_sox_0e2443_5cb1e3"
    )
    assert lowercase_hex_in_stem("tokyo_shoguns_small") == "tokyo_shoguns_small"
    assert (
        lowercase_hex_in_stem("World_Baseball_Classic_WBC_003366_ffffff")
        == "World_Baseball_Classic_WBC_003366_ffffff"
    )
    assert (
        lowercase_hex_in_stem("Global_Amateur_Championship_GAC")
        == "Global_Amateur_Championship_GAC"
    )


def test_lowercase_hex_preserves_parsed_colours():
    before = "annapurna_mr_419C22_000000_FECE2E_419C22.png"
    after = f"{lowercase_hex_in_stem(Path(before).stem)}.png"
    assert parse_logo_filename(before) == parse_logo_filename(after)


def test_build_rename_plan_skips_already_lowercase(tmp_path):
    teams = tmp_path / "teams"
    teams.mkdir(parents=True)
    (teams / "tokyo_shoguns_0a1b2c_d4e5f6.png").write_bytes(b"png")
    (teams / "tokyo_shoguns_small.png").write_bytes(b"png")

    renames, collisions = build_rename_plan(tmp_path, folders=("teams",))
    assert renames == []
    assert collisions == []


def test_build_rename_plan_renames_uppercase_hex(tmp_path):
    teams = tmp_path / "teams"
    teams.mkdir(parents=True)
    source = teams / "la_paz_condores_002f87_d11f2d_FFE351.png"
    source.write_bytes(b"png")

    renames, collisions = build_rename_plan(tmp_path, folders=("teams",))
    assert collisions == []
    assert len(renames) == 1
    assert renames[0][0] == source
    assert renames[0][1].name == "la_paz_condores_002f87_d11f2d_ffe351.png"


@pytest.mark.skipif(sys.platform == "win32", reason="Case-only filename pairs cannot coexist on Windows")
def test_build_rename_plan_detects_case_only_collisions(tmp_path):
    teams = tmp_path / "teams"
    teams.mkdir(parents=True)
    (teams / "sample_AAAAAA_000000.png").write_bytes(b"a")
    (teams / "sample_aaaaaa_000000.png").write_bytes(b"b")

    renames, collisions = build_rename_plan(tmp_path, folders=("teams",))
    assert renames == []
    assert len(collisions) == 1
    assert "sample_AAAAAA_000000.png" in collisions[0]
    assert "sample_aaaaaa_000000.png" in collisions[0]
