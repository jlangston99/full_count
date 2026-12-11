import os
import csv
import xml.etree.ElementTree as ET
from collections import defaultdict

INPUT_XML = "C:/Users/jackl/OneDrive/Documents/GitHub/new OOTP Game/data/geography.xml"
OUT_DIR = "C:/Users/jackl/OneDrive/Documents/GitHub/new OOTP Game/data/csv"

os.makedirs(OUT_DIR, exist_ok=True)

tree = ET.parse(INPUT_XML)
root = tree.getroot()

def write_csv(name, header, rows):
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

# ---------------- WORLD ----------------
write_csv(
    "world.csv",
    ["id", "name", "version", "timestamp"],
    [[root.get("id"), root.get("name"), root.get("version"), root.get("timestamp")]]
)

# ---------------- ETHNICITIES ----------------
eth_rows = []
for eth in root.find("ETHNICITIES").findall("ETHNICITY"):
    eth_rows.append([
        eth.get("id"),
        eth.get("name"),
        eth.get("name_korean"),
        eth.get("african"),
        eth.get("asian"),
        eth.get("east_indian"),
        eth.get("caucasian"),
        eth.get("hispanic"),
    ])

write_csv("ethnicities.csv",
          ["id","name","name_korean","african","asian","east_indian","caucasian","hispanic"],
          eth_rows)

# ---------------- CONTINENTS / NATIONS / STATES / CITIES ----------------
continent_rows = []
nation_rows = []
ethn_rows = []
second_rows = []
state_rows = []
city_rows = []

continents = root.find("CONTINENTS")

for cont in continents.findall("CONTINENT"):
    cont_id = cont.get("id")

    continent_rows.append([
        cont_id,
        cont.get("name"),
        cont.get("name_korean"),
        cont.get("pop"),
        cont.get("etid"),
        cont.get("abbr"),
        cont.get("dem"),
        cont.get("abbr_korean"),
        cont.get("dem_korean"),
    ])

    nations = cont.find("NATIONS")
    if nations is None:
        continue

    for nation in nations.findall("NATION"):
        nid = nation.get("id")

        nation_rows.append([
            nid,
            cont_id,
            nation.get("name"),
            nation.get("name_korean"),
            nation.get("short_korean"),
            nation.get("pop"),
            nation.get("etid"),
            nation.get("capid"),
            nation.get("gender"),
            nation.get("bbqual"),
            nation.get("abbr"),
            nation.get("abbr_korean"),
            nation.get("dem"),
            nation.get("dem_korean"),
            nation.get("time_zone"),
            nation.get("observes_dst"),
        ])

        # ETHN_PCTS
        ethn = nation.find("ETHN_PCTS")
        if ethn is not None:
            for e in ethn.findall("ETHN_PCT"):
                ethn_rows.append([nid, e.get("etid"), e.get("pct")])

        # SECOND_NATIONS (if exists)
        sec = nation.find("SECOND_NATIONS")
        if sec is not None:
            for sn in sec.findall("SECOND_NATIONS"):
                second_rows.append([
                    nid,
                    sn.get("id"),
                    sn.get("pct"),
                    sn.get("use_name"),
                ])

        # STATES
        states = nation.find("STATES")
        if states is not None:
            for state in states.findall("STATE"):
                sid = state.get("id")

                state_rows.append([
                    sid,
                    nid,
                    state.get("name"),
                    state.get("name_korean"),
                    state.get("pop"),
                    state.get("abbr"),
                    state.get("abbr_korean"),
                ])

                cities = state.find("CITIES")
                if cities is not None:
                    for city in cities.findall("CITY"):
                        city_rows.append([
                            city.get("id"),
                            sid,
                            city.get("name"),
                            city.get("name_korean"),
                            city.get("pop"),
                            city.get("lat"),
                            city.get("long"),
                            city.get("abbr"),
                            city.get("abbr_korean"),
                        ])

# write continent/nation tables
write_csv("continents.csv",
          ["id","name","name_korean","pop","etid","abbr","dem","abbr_korean","dem_korean"],
          continent_rows)

write_csv("nations.csv",
          ["id","continent_id","name","name_korean","short_korean","pop","etid","capid","gender","bbqual","abbr","abbr_korean","dem","dem_korean","time_zone","observes_dst"],
          nation_rows)

write_csv("nation_ethnicities.csv", ["nation_id","ethnicity_id","pct"], ethn_rows)
write_csv("second_nations.csv", ["nation_id","second_nation_id","pct","use_name"], second_rows)

write_csv("states.csv",
          ["id","nation_id","name","name_korean","pop","abbr","abbr_korean"],
          state_rows)

write_csv("cities.csv",
          ["id","state_id","name","name_korean","pop","lat","long","abbr","abbr_korean"],
          city_rows)

# ---------------- REGIONS ----------------
region_rows = []
region_state_rows = []
region_nation_rows = []

regions = root.find("REGIONS")

for region in regions.findall("REGION"):
    rid = region.get("id")

    region_rows.append([
        rid,
        region.get("sort_order"),
        region.get("name"),
        region.get("name_korean"),
    ])

    rs = region.find("REGION_STATES")
    if rs is not None:
        for s in rs.findall("REGION_STATE"):
            region_state_rows.append([rid, s.get("id")])

    rn = region.find("REGION_NATIONS")
    if rn is not None:
        for n in rn.findall("REGION_NATION"):
            region_nation_rows.append([rid, n.get("id")])

write_csv("regions.csv",
          ["id","sort_order","name","name_korean"],
          region_rows)

write_csv("region_states.csv", ["region_id","state_id"], region_state_rows)
write_csv("region_nations.csv", ["region_id","nation_id"], region_nation_rows)

print("Export complete.")