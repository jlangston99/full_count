"""
================================================================================
FILE GUIDE — rebuild_first_nations_geography.py (data authoring tool)
================================================================================

What this script does:
    Updates geography data for "First Nations" (indigenous nations in the game
    world) inside data/geography.xml and the CSV exports in data/csv/.
    It replaces old placeholder rows with a curated list of states/cities.

Who runs it:
    A developer when editing world geography — NOT part of normal gameplay.

Output files touched:
    - data/geography.xml
    - data/csv/states.csv, cities.csv (and related CSV rows)

Plain English:
    Think of this as a mail-merge for map data: the ENTRIES list at the top
    is the source of truth; the script writes those rows into XML and CSV.
================================================================================

Rebuild First Nations states/cities in geography.xml and workspace CSVs.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEO = ROOT / "data" / "geography.xml"
CSV_DIR = ROOT / "data" / "csv"

NATION_ID = "254"
NATION_POP = "10100000"
CAP_CITY_ID = "95479"

# state_id, city_id, state, city, pop, lat, long, state_abbr, city_abbr, state_ko, city_ko
ENTRIES: list[tuple] = [
    (3402, 95479, "Haudenosaunee", "Syracuse", 1500000, 43.04000, -76.14000, "HAU", "SYR", "호덴로소니", "시라쿠스"),
    (3403, 95480, "Cherokee", "Cherokee", 1000000, 36.75000, -98.36000, "CHR", "CHR", "체로키", "체로키"),
    (3404, 95481, "Navajo", "Window Rock", 750000, 35.68000, -109.05000, "NAV", "WIN", "나바호", "윈도록"),
    (3405, 95482, "Anishinaabe", "Thunder Bay", 700000, 48.42000, -89.28000, "ANI", "TBY", "아니시나abe", "선더베이"),
    (3406, 95483, "Lakota", "Rapid City", 650000, 44.08000, -103.23000, "LAK", "RAP", "라코타", "래피드시티"),
    (3407, 95484, "Inuit", "Iqaluit", 500000, 63.74000, -68.55000, "INU", "IQA", "이뉴잇", "이칼루이트"),
    (3408, 95485, "Creek", "Okmulgee", 500000, 35.63000, -95.96000, "CRK", "OKM", "크릭", "옥멀지"),
    (3409, 95486, "Pueblo", "Santa Fe", 500000, 35.68000, -105.95000, "PUE", "SAN", "푸에블로", "산타페"),
    (3410, 95487, "Muckleshoot", "Seattle", 500000, 47.62000, -122.35000, "MUK", "SEA", "머클슛", "시애틀"),
    (3411, 95488, "Métis", "Winnipeg", 400000, 49.88000, -97.17000, "MET", "WPG", "메티스", "위니펙"),
    (3412, 95489, "Apache", "Mescalero", 400000, 33.16000, -105.77000, "APA", "MES", "아파치", "메스칼레로"),
    (3413, 95490, "Seminole", "Hollywood", 400000, 26.03000, -80.16000, "SEM", "HWD", "세미놀", "할리우드"),
    (3414, 95491, "Choctaw", "Durant", 400000, 33.98000, -96.39000, "CHO", "DUR", "초크토", "듀랜트"),
    (3415, 95492, "Blackfoot", "Lethbridge", 300000, 49.69000, -112.83000, "BLF", "LBG", "블랙풋", "레스브리지"),
    (3416, 95493, "Cree", "Prince Albert", 300000, 53.20000, -105.75000, "CRE", "PRI", "크리", "프린스앨버트"),
    (3417, 95494, "Shosone", "Elko", 100000, 40.84000, -115.76000, "SHO", "ELK", "쇼숀", "엘코"),
    (3418, 95495, "Ute", "Salt Lake City", 100000, 40.78000, -111.93000, "UTE", "SLC", "유트", "솔트레이크시티"),
    (3419, 95496, "Spokane", "Spokane", 100000, 47.67000, -117.41000, "SPO", "SPK", "스포캔", "스포케인"),
    (3420, 95497, "Pomo", "Sacramento", 100000, 38.57000, -121.47000, "POM", "SAC", "포모", "새크라멘토"),
    (3421, 95498, "Sioux", "Sioux City", 100000, 42.50000, -96.39000, "SIO", "SIO", "수", "수시티"),
    (3436, 95633, "Salish Coast", "Vancouver", 500000, 49.28000, -123.12000, "SAL", "VAN", "세일리시 해안", "밴쿠버"),
    (3438, 95643, "Quechua", "Machu Picchu", 300000, -13.16310, -72.54500, "QUE", "MAC", "케추아", "마추픽추"),
]


def build_states_xml() -> str:
    lines = ["          <STATES>"]
    for state_id, city_id, state, city, pop, lat, lon, st_abbr, ct_abbr, st_ko, ct_ko in ENTRIES:
        lines.append(
            f'            <STATE name="{state}" name_korean="{st_ko}" pop="{pop}" '
            f'abbr="{st_abbr}" abbr_korean="{st_abbr}" id="{state_id}">'
        )
        lines.append("              <CITIES>")
        lines.append(
            f'                <CITY id="{city_id}" state_id="{state_id}" name="{city}" '
            f'name_korean="{ct_ko}" pop="{pop}" lat="{lat:.5f}" long="{lon:.5f}" '
            f'abbr="{ct_abbr}" abbr_korean="{ct_abbr}" />'
        )
        lines.append("              </CITIES>")
        lines.append("            </STATE>")
    lines.append("          </STATES>")
    return "\n".join(lines)


def patch_geography_xml() -> None:
    text = GEO.read_text(encoding="utf-8")
    text = re.sub(
        r'(<NATION name="First Nations"[^>]*capid=")\d+(")',
        rf"\g<1>{CAP_CITY_ID}\2",
        text,
        count=1,
    )
    pattern = (
        r'(<NATION name="First Nations"[\s\S]*?<SECOND_NATIONS />\s*)'
        r"<STATES>[\s\S]*?</STATES>"
    )
    replacement = rf"\g<1>{build_states_xml()}"
    new_text, count = re.subn(pattern, replacement, text, count=1)
    if count != 1:
        raise SystemExit(f"Failed to patch First Nations STATES block (matches={count})")
    GEO.write_text(new_text, encoding="utf-8")
    print(f"Patched {GEO}")


def patch_nations_csv() -> None:
    path = CSV_DIR / "nations.csv"
    rows: list[list[str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows.append(header)
        for row in reader:
            if row and row[0] == NATION_ID:
                row[7] = CAP_CITY_ID
                row[5] = NATION_POP
            rows.append(row)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        csv.writer(handle).writerows(rows)
    print(f"Patched {path}")


def patch_states_csv() -> None:
    path = CSV_DIR / "states.csv"
    rows: list[list[str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows.append(header)
        for row in reader:
            if not row:
                continue
            nation_id = row[1]
            state_id = row[0]
            if nation_id == NATION_ID or state_id in {str(e[0]) for e in ENTRIES} or state_id == "3401":
                continue
            rows.append(row)
    for entry in ENTRIES:
        state_id, _city_id, state, _city, pop, *_rest, st_abbr, _ct_abbr, st_ko, _ct_ko = entry
        rows.append([str(state_id), NATION_ID, state, st_ko, str(pop), st_abbr, st_abbr])
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        csv.writer(handle).writerows(rows)
    print(f"Patched {path}")


def patch_cities_csv() -> None:
    path = CSV_DIR / "cities.csv"
    remove_ids = {"95478", "95479"} | {str(e[1]) for e in ENTRIES}
    rows: list[list[str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows.append(header)
        for row in reader:
            if not row or row[0] in remove_ids:
                continue
            rows.append(row)
    for state_id, city_id, _state, city, pop, lat, lon, _st_abbr, ct_abbr, _st_ko, ct_ko in ENTRIES:
        rows.append(
            [
                str(city_id),
                str(state_id),
                city,
                ct_ko,
                str(pop),
                f"{lat:.5f}",
                f"{lon:.5f}",
                ct_abbr,
                ct_abbr,
            ]
        )
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        csv.writer(handle).writerows(rows)
    print(f"Patched {path}")


def main() -> None:
    patch_geography_xml()
    patch_nations_csv()
    patch_states_csv()
    patch_cities_csv()
    total_city_pop = sum(e[4] for e in ENTRIES)
    print(f"Nation pop: {NATION_POP}; sum of city pops: {total_city_pop}")


if __name__ == "__main__":
    main()
