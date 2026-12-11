from __future__ import annotations

"""
FILE GUIDE — ballpark seed data from TSV
========================================
What this file does:
    Reads stadium definitions from data/ballparks.tsv and inserts or updates
    Ballpark rows in the database. Also merges tournament host city config.

Who calls it:
    seed.py during initial seed and repair_database() when ballparks change.

Key concepts:
    - Park factors are stored as integers where 100 is league average.
    - Fence distances affect mild pull-side geometry bonuses in the sim.
"""

import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import ROOT_DIR
from backend.models import Ballpark
from backend.tournament_hosts import TOURNAMENT_HOST_CONFIG

BALLPARKS_TSV = ROOT_DIR / "data" / "ballparks.tsv"

TSV_COLUMNS = (
    "Country",
    "City",
    "Stadium",
    "LF_Pole",
    "LF",
    "LCF_Gap",
    "CF",
    "RCF_Gap",
    "RF",
    "RF_Pole",
    "HR",
    "Double",
    "Triple",
    "Single",
    "Contact",
    "HR_LHB",
    "HR_RHB",
    "Double_LHB",
    "Double_RHB",
    "Triple_LHB",
    "Triple_RHB",
    "Single_LHB",
    "Single_RHB",
    "Contact_LHB",
    "Contact_RHB",
)


@dataclass(frozen=True)
class FenceDistances:
    lf_pole: int = 330
    lf: int = 330
    lcf_gap: int = 375
    cf: int = 400
    rcf_gap: int = 375
    rf: int = 330
    rf_pole: int = 330


@dataclass(frozen=True)
class BallparkSeed:
    city: str
    country: str
    name: str
    hr_factor: int = 100
    double_factor: int = 100
    triple_factor: int = 100
    single_factor: int = 100
    contact_factor: int = 100
    hr_factor_lhb: int | None = None
    hr_factor_rhb: int | None = None
    double_factor_lhb: int | None = None
    double_factor_rhb: int | None = None
    triple_factor_lhb: int | None = None
    triple_factor_rhb: int | None = None
    single_factor_lhb: int | None = None
    single_factor_rhb: int | None = None
    contact_factor_lhb: int | None = None
    contact_factor_rhb: int | None = None
    fences: FenceDistances | None = None


def _int_field(row: dict[str, str], column: str) -> int:
    value = row[column].strip()
    if not value:
        raise ValueError(f"Missing {column} for {row.get('City')}, {row.get('Country')}")
    return int(value)


def load_ballpark_seeds(path: Path | None = None) -> list[BallparkSeed]:
    """Parse ballparks.tsv into a list of BallparkSeed records."""
    tsv_path = path or BALLPARKS_TSV
    with tsv_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames != list(TSV_COLUMNS):
            raise ValueError(
                f"Unexpected ballparks.tsv columns: {reader.fieldnames!r}; expected {list(TSV_COLUMNS)!r}"
            )
        seeds: list[BallparkSeed] = []
        for row in reader:
            stadium = row["Stadium"].strip()
            if not stadium:
                raise ValueError(f"Missing Stadium for {row['City']}, {row['Country']}")
            fences = FenceDistances(
                lf_pole=_int_field(row, "LF_Pole"),
                lf=_int_field(row, "LF"),
                lcf_gap=_int_field(row, "LCF_Gap"),
                cf=_int_field(row, "CF"),
                rcf_gap=_int_field(row, "RCF_Gap"),
                rf=_int_field(row, "RF"),
                rf_pole=_int_field(row, "RF_Pole"),
            )
            seeds.append(
                BallparkSeed(
                    city=row["City"].strip(),
                    country=row["Country"].strip(),
                    name=stadium,
                    hr_factor=_int_field(row, "HR"),
                    double_factor=_int_field(row, "Double"),
                    triple_factor=_int_field(row, "Triple"),
                    single_factor=_int_field(row, "Single"),
                    contact_factor=_int_field(row, "Contact"),
                    hr_factor_lhb=_int_field(row, "HR_LHB"),
                    hr_factor_rhb=_int_field(row, "HR_RHB"),
                    double_factor_lhb=_int_field(row, "Double_LHB"),
                    double_factor_rhb=_int_field(row, "Double_RHB"),
                    triple_factor_lhb=_int_field(row, "Triple_LHB"),
                    triple_factor_rhb=_int_field(row, "Triple_RHB"),
                    single_factor_lhb=_int_field(row, "Single_LHB"),
                    single_factor_rhb=_int_field(row, "Single_RHB"),
                    contact_factor_lhb=_int_field(row, "Contact_LHB"),
                    contact_factor_rhb=_int_field(row, "Contact_RHB"),
                    fences=fences,
                )
            )
    return seeds


@lru_cache(maxsize=1)
def _ballpark_seeds_cached() -> tuple[BallparkSeed, ...]:
    return tuple(load_ballpark_seeds())


BALLPARK_SEEDS: list[BallparkSeed] = list(_ballpark_seeds_cached())


MALTBY_PARK = BallparkSeed(
    city="Monroe",
    country="USA",
    name="Maltby Park",
    fences=FenceDistances(),
)


def _ballpark_payload(spec: BallparkSeed) -> dict:
    fences = spec.fences or FenceDistances()
    return {
        "name": spec.name,
        "hr_factor": spec.hr_factor,
        "double_factor": spec.double_factor,
        "triple_factor": spec.triple_factor,
        "single_factor": spec.single_factor,
        "contact_factor": spec.contact_factor,
        "hr_factor_lhb": spec.hr_factor_lhb,
        "hr_factor_rhb": spec.hr_factor_rhb,
        "double_factor_lhb": spec.double_factor_lhb,
        "double_factor_rhb": spec.double_factor_rhb,
        "triple_factor_lhb": spec.triple_factor_lhb,
        "triple_factor_rhb": spec.triple_factor_rhb,
        "single_factor_lhb": spec.single_factor_lhb,
        "single_factor_rhb": spec.single_factor_rhb,
        "contact_factor_lhb": spec.contact_factor_lhb,
        "contact_factor_rhb": spec.contact_factor_rhb,
        "lf_pole_ft": fences.lf_pole,
        "lf_ft": fences.lf,
        "lcf_gap_ft": fences.lcf_gap,
        "cf_ft": fences.cf,
        "rcf_gap_ft": fences.rcf_gap,
        "rf_ft": fences.rf,
        "rf_pole_ft": fences.rf_pole,
    }


def ensure_maltby_park(db: Session) -> Ballpark:
    """Create Maltby Park (neutral 100 factors) in Monroe, WA, USA if missing."""
    existing = db.scalar(
        select(Ballpark).where(
            Ballpark.city == MALTBY_PARK.city,
            Ballpark.country == MALTBY_PARK.country,
        )
    )
    if existing is not None:
        if existing.name != MALTBY_PARK.name:
            existing.name = MALTBY_PARK.name
        return existing
    row = Ballpark(
        city=MALTBY_PARK.city,
        country=MALTBY_PARK.country,
        **_ballpark_payload(MALTBY_PARK),
    )
    db.add(row)
    db.flush()
    return row


def seed_ballparks(db: Session) -> None:
    """Insert or update all ballparks from the TSV file; ensure Maltby Park exists."""
    existing = {
        (row.city, row.country): row
        for row in db.scalars(select(Ballpark)).all()
    }
    for spec in load_ballpark_seeds():
        key = (spec.city, spec.country)
        payload = _ballpark_payload(spec)
        row = existing.get(key)
        if row is None:
            db.add(Ballpark(city=spec.city, country=spec.country, **payload))
        else:
            for field, value in payload.items():
                setattr(row, field, value)
    db.flush()
    ensure_maltby_park(db)
    db.flush()


def apply_tournament_host_config(tournament_abbr: str | None, spec: dict) -> dict:
    """Merge host city rotation settings from TOURNAMENT_HOST_CONFIG into a tournament spec."""
    merged = dict(spec)
    if tournament_abbr and tournament_abbr in TOURNAMENT_HOST_CONFIG:
        merged.update(TOURNAMENT_HOST_CONFIG[tournament_abbr])
    return merged
