from __future__ import annotations

"""
FILE GUIDE — procedural player names
====================================
What this file does:
    Parses OOTP-style names.xml and geography.xml to generate realistic player
    names weighted by ethnicity and nation. Powers roster seeding and roster fill.

Who calls it:
    seed.py, roster_fill.py, and any code that needs random player names.

Key concepts:
    - Ethnicity (etid): name pool keyed by cultural background.
    - NationProfile: links a country to ethnicity weights and baseball quality.
    - WeightedPool: random name draw respecting frequency weights from XML.
"""

import random
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import DefaultDict

from backend.config import get_settings


REGION_CONTINENT_MAP = {
    "NAMER": {"North America", "Central America"},
    "SAMER": {"South America"},
    "EURO": {"Europe"},
    "ASIA": {"Asia"},
    "AFRICA": {"Africa"},
    "ANZ": {"Oceania"},
    "WORLD": set(),
    "INDIA": set(),
    "MIDEAST": set(),
    "CARIB": {"Central America", "North America"},
}


def _safe_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    stripped = value.strip()
    if not stripped:
        return default
    return int(stripped)


@dataclass(frozen=True)
class WeightedPool:
    """A list of names with weights for weighted random selection."""

    names: tuple[str, ...]
    weights: tuple[int, ...]

    def draw(self, rng: random.Random) -> str:
        """Pick one name from the pool using the configured weights."""
        if not self.names:
            return "Unknown"
        return rng.choices(self.names, weights=self.weights, k=1)[0]


@dataclass(frozen=True)
class NationProfile:
    """Geography and ethnicity data for one nation from geography.xml."""

    source_id: int
    name: str
    abbreviation: str
    continent: str
    region_code: str
    baseball_quality: int
    population: int
    primary_etid: int | None
    ethnicity_weights: tuple[tuple[int, int], ...]


class OOTPNameGenerator:
    """Loads name/geography XML and generates culturally appropriate player names."""

    def __init__(self, names_xml_path: Path | None = None, geography_xml_path: Path | None = None) -> None:
        settings = get_settings()
        self.names_xml_path = self._resolve_path(
            names_xml_path or settings.names_xml_path,
            settings.fallback_names_xml_path,
        )
        self.geography_xml_path = self._resolve_path(
            geography_xml_path or settings.geography_xml_path,
            settings.fallback_geography_xml_path,
        )
        self.first_name_pools: dict[int, WeightedPool] = {}
        self.last_name_pools: dict[int, WeightedPool] = {}
        self.ethnicity_names: dict[int, str] = {}
        self.nations: dict[str, NationProfile] = {}
        self.nations_by_source_id: dict[int, NationProfile] = {}
        self.nations_by_region: dict[str, list[NationProfile]] = defaultdict(list)
        self._loaded = False
        # SIM-298: nationality weights are static for a region; roster fill picks hundreds of times.
        self._region_choice_cache: dict[str, tuple[list, list[float]]] = {}

    @staticmethod
    def _resolve_path(primary: Path, fallback: Path) -> Path:
        if primary.exists():
            return primary
        return fallback

    def ensure_loaded(self) -> None:
        """Parse XML files on first use (lazy loading)."""
        if self._loaded:
            return
        self._parse_geography()
        self._parse_names()
        self._loaded = True

    def _parse_geography(self) -> None:
        current_continent = "World"
        for event, elem in ET.iterparse(self.geography_xml_path, events=("start", "end")):
            if event == "start" and elem.tag == "CONTINENT":
                current_continent = elem.attrib.get("name", "World")
                continue

            if event == "end" and elem.tag == "ETHNICITY":
                ethnicity_id = _safe_int(elem.attrib.get("id"))
                self.ethnicity_names[ethnicity_id] = elem.attrib.get("name", f"Ethnicity {ethnicity_id}")

            if event == "end" and elem.tag == "NATION":
                nation_name = elem.attrib["name"]
                bbqual = _safe_int(elem.attrib.get("bbqual"))
                primary_etid = elem.attrib.get("etid")
                ethnicities: list[tuple[int, int]] = []
                ethn_pct_container = elem.find("ETHN_PCTS")
                if ethn_pct_container is not None:
                    for child in ethn_pct_container.findall("ETHN_PCT"):
                        # Ethnicity id 0 ("U.S. Modern") is valid, so missing
                        # attributes must map to -1 rather than 0.
                        etid = _safe_int(
                            child.attrib.get("ethnicity_id", child.attrib.get("etid")),
                            default=-1,
                        )
                        pct = _safe_int(child.attrib.get("pct"))
                        if etid >= 0:
                            ethnicities.append((etid, max(1, pct)))

                primary_etid_int = _safe_int(primary_etid, default=-1)
                if not ethnicities and primary_etid_int >= 0:
                    ethnicities.append((primary_etid_int, 100))

                profile = NationProfile(
                    source_id=_safe_int(elem.attrib.get("id")),
                    name=nation_name,
                    abbreviation=elem.attrib.get("abbr", nation_name[:3].upper()),
                    continent=current_continent,
                    region_code=self._continent_to_region(current_continent, nation_name),
                    baseball_quality=max(0, min(6, bbqual)),
                    population=max(1, _safe_int(elem.attrib.get("pop"), default=1)),
                    primary_etid=primary_etid_int if primary_etid_int >= 0 else None,
                    ethnicity_weights=tuple(ethnicities),
                )
                self.nations[nation_name] = profile
                self.nations_by_source_id[profile.source_id] = profile
                self.nations_by_region[profile.region_code].append(profile)
                elem.clear()

    def _parse_names(self) -> None:
        first_names: DefaultDict[int, list[tuple[str, int]]] = defaultdict(list)
        last_names: DefaultDict[int, list[tuple[str, int]]] = defaultdict(list)
        current_bucket = "first"

        for event, elem in ET.iterparse(self.names_xml_path, events=("start", "end")):
            if event == "start":
                if elem.tag == "FIRST_NAMES":
                    current_bucket = "first"
                elif elem.tag == "LAST_NAMES":
                    current_bucket = "last"
                continue

            if elem.tag != "N":
                continue

            en = elem.findtext("EN")
            nl = elem.find("NL")
            if not en or nl is None:
                elem.clear()
                continue

            target = first_names if current_bucket == "first" else last_names
            for locale in nl.findall("L"):
                lid = locale.attrib.get("lid")
                dist = locale.attrib.get("dist", "1")
                if lid is None:
                    continue
                # lid 0 is the U.S. (Modern) locale, so 0 must not be filtered out
                lid_int = _safe_int(lid, default=-1)
                if lid_int >= 0:
                    target[lid_int].append((en, max(1, _safe_int(dist, default=1))))
            elem.clear()

        self.first_name_pools = {lid: self._build_pool(entries) for lid, entries in first_names.items()}
        self.last_name_pools = {lid: self._build_pool(entries) for lid, entries in last_names.items()}

    @staticmethod
    def _build_pool(entries: list[tuple[str, int]]) -> WeightedPool:
        names, weights = zip(*entries) if entries else ((), ())
        return WeightedPool(tuple(names), tuple(weights))

    @staticmethod
    def _continent_to_region(continent: str, nation_name: str) -> str:
        if nation_name == "India":
            return "INDIA"
        if nation_name in {"Saudi Arabia", "United Arab Emirates", "Iran", "Iraq", "Israel", "Jordan"}:
            return "MIDEAST"
        if continent in REGION_CONTINENT_MAP["NAMER"]:
            return "NAMER"
        if continent in REGION_CONTINENT_MAP["SAMER"]:
            return "SAMER"
        if continent in REGION_CONTINENT_MAP["EURO"]:
            return "EURO"
        if continent in REGION_CONTINENT_MAP["ASIA"]:
            return "ASIA"
        if continent in REGION_CONTINENT_MAP["AFRICA"]:
            return "AFRICA"
        if continent in REGION_CONTINENT_MAP["ANZ"]:
            return "ANZ"
        return "WORLD"

    def get_nations_for_region(self, region: str) -> list[NationProfile]:
        self.ensure_loaded()
        if region == "WORLD":
            return list(self.nations.values())
        if region == "CARIB":
            return [
                nation
                for nation in self.nations.values()
                if nation.name in {
                    "Cuba",
                    "Dominican Republic",
                    "Puerto Rico",
                    "Jamaica",
                    "Bahamas",
                    "Haiti",
                    "Panama",
                    "Venezuela",
                }
            ]
        nations = self.nations_by_region.get(region)
        return list(nations) if nations else list(self.nations.values())

    def get_nation(self, name: str) -> NationProfile | None:
        self.ensure_loaded()
        return self.nations.get(name)

    def nation_by_source_id(self, source_id: int) -> NationProfile | None:
        """Look up a nation profile by geography.xml / nations.csv id."""
        self.ensure_loaded()
        return self.nations_by_source_id.get(source_id)

    def _choose_nation(self, region: str, rng: random.Random) -> NationProfile:
        from backend.nation_gdp import resolve_gdp_per_capita
        from backend.nation_quality import nationality_weights

        nations = self.get_nations_for_region(region)
        weights = nationality_weights(
            [nation.baseball_quality for nation in nations],
            [nation.population for nation in nations],
            [
                resolve_gdp_per_capita(abbreviation=nation.abbreviation, continent=nation.continent)
                for nation in nations
            ],
        )
        return rng.choices(nations, weights=weights, k=1)[0]

    def choose_nation_for_league_region(self, league_region: str, rng: random.Random | None = None) -> NationProfile:
        """Pick a nationality using the 60/10/10/10/10 effective-quality blend."""
        from backend.nation_gdp import resolve_gdp_per_capita
        from backend.nation_quality import nationality_weights
        from backend.region_data import nation_source_ids_for_league_region

        self.ensure_loaded()
        rng = rng or random.Random()
        cached = self._region_choice_cache.get(league_region)
        if cached is None:
            source_ids = nation_source_ids_for_league_region(league_region)
            candidates: list = []
            weights: list[float] = []
            if source_ids:
                id_set = set(source_ids)
                candidates = [nation for nation in self.nations.values() if nation.source_id in id_set]
                if candidates:
                    weights = nationality_weights(
                        [nation.baseball_quality for nation in candidates],
                        [nation.population for nation in candidates],
                        [
                            resolve_gdp_per_capita(abbreviation=nation.abbreviation, continent=nation.continent)
                            for nation in candidates
                        ],
                    )
            self._region_choice_cache[league_region] = (candidates, weights)
        else:
            candidates, weights = cached
        if candidates and weights:
            return rng.choices(candidates, weights=weights, k=1)[0]
        return self._choose_nation(league_region if league_region != "World" else "WORLD", rng)

    def generate_name_for_nation(self, nation: NationProfile, rng: random.Random | None = None) -> tuple[str, NationProfile]:
        self.ensure_loaded()
        rng = rng or random.Random()
        ethnicity_id = self._choose_ethnicity_id(nation, rng)
        if ethnicity_id is None:
            return f"Alex {nation.name.replace(' ', '')}", nation
        first_pool = self.first_name_pools.get(ethnicity_id) or next(iter(self.first_name_pools.values()))
        last_pool = self.last_name_pools.get(ethnicity_id) or next(iter(self.last_name_pools.values()))
        return f"{first_pool.draw(rng)} {last_pool.draw(rng)}", nation

    def _choose_ethnicity_id(self, nation: NationProfile, rng: random.Random) -> int | None:
        if nation.ethnicity_weights:
            values = [etid for etid, _ in nation.ethnicity_weights]
            weights = [weight for _, weight in nation.ethnicity_weights]
            return rng.choices(values, weights=weights, k=1)[0]
        return nation.primary_etid

    def generate_name(self, region: str, rng: random.Random | None = None) -> tuple[str, NationProfile]:
        self.ensure_loaded()
        rng = rng or random.Random()
        nation = self._choose_nation(region, rng)
        ethnicity_id = self._choose_ethnicity_id(nation, rng)
        if ethnicity_id is None:
            first_name = "Alex"
            last_name = nation.name.replace(" ", "")
        else:
            first_pool = self.first_name_pools.get(ethnicity_id) or next(iter(self.first_name_pools.values()))
            last_pool = self.last_name_pools.get(ethnicity_id) or next(iter(self.last_name_pools.values()))
            first_name = first_pool.draw(rng)
            last_name = last_pool.draw(rng)
        return f"{first_name} {last_name}", nation

    def _resolve_nation(self, country: str) -> NationProfile | None:
        nation = self.nations.get(country)
        if nation is not None:
            return nation
        aliases = {
            "United States": "USA",
            "The United States": "USA",
            "US": "USA",
            "U.S.": "USA",
            "U.S.A.": "USA",
            "Chinese Taipei": "Taiwan",
            "Holland": "The Netherlands",
            "Netherlands": "The Netherlands",
            "Czech Republic": "Czechia",
            "Korea": "South Korea",
            "Ivory Coast": "Côte d'Ivoire",
            "Turkey": "Türkiye",
            "UK": "England",
            "United Kingdom": "England",
            "Virgin Islands": "US Virgin Islands",
            "U.S. Virgin Islands": "US Virgin Islands",
            "United States Virgin Islands": "US Virgin Islands",
        }
        mapped = aliases.get(country)
        if mapped:
            return self.nations.get(mapped)
        return None

    def generate_name_for_country(self, country: str, fallback_region: str = "WORLD", rng: random.Random | None = None) -> tuple[str, NationProfile]:
        self.ensure_loaded()
        rng = rng or random.Random()
        nation = self._resolve_nation(country)
        if nation is None:
            return self.generate_name(fallback_region, rng=rng)
        ethnicity_id = self._choose_ethnicity_id(nation, rng)
        if ethnicity_id is None:
            return f"Alex {country.replace(' ', '')}", nation
        first_pool = self.first_name_pools.get(ethnicity_id) or next(iter(self.first_name_pools.values()))
        last_pool = self.last_name_pools.get(ethnicity_id) or next(iter(self.last_name_pools.values()))
        return f"{first_pool.draw(rng)} {last_pool.draw(rng)}", nation

    def generate_roster_names(self, region: str, count: int, seed: int | None = None) -> list[dict[str, str]]:
        rng = random.Random(seed)
        generated: list[dict[str, str]] = []
        for _ in range(count):
            full_name, nation = self.generate_name(region, rng=rng)
            generated.append(
                {
                    "name": full_name,
                    "nation": nation.name,
                    "nation_abbr": nation.abbreviation,
                    "region": nation.region_code,
                }
            )
        return generated


_NAME_GENERATOR: OOTPNameGenerator | None = None


def get_name_generator() -> OOTPNameGenerator:
    """Return a process-wide singleton name generator."""
    global _NAME_GENERATOR
    if _NAME_GENERATOR is None:
        _NAME_GENERATOR = OOTPNameGenerator()
        _NAME_GENERATOR.ensure_loaded()
    return _NAME_GENERATOR

