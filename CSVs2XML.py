import os
import csv
import xml.etree.ElementTree as ET
from collections import defaultdict

CSV_DIR = "C:/Users/jackl/OneDrive/Documents/GitHub/new OOTP Game/data/csv"
OUTPUT_XML = "C:/Users/jackl/OneDrive/Documents/GitHub/new OOTP Game/data/geography_rebuilt.xml"

def read_csv(name):
    with open(os.path.join(CSV_DIR, name), encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))

world = read_csv("world.csv")[0]
ethnicities = read_csv("ethnicities.csv")
continents = read_csv("continents.csv")
nations = read_csv("nations.csv")
nation_eth = read_csv("nation_ethnicities.csv")
second_nations = read_csv("second_nations.csv")
states = read_csv("states.csv")
cities = read_csv("cities.csv")
regions = read_csv("regions.csv")
region_states = read_csv("region_states.csv")
region_nations = read_csv("region_nations.csv")

# ---------------- INDEXES ----------------
states_by_nation = defaultdict(list)
cities_by_state = defaultdict(list)
eth_by_nation = defaultdict(list)
second_by_nation = defaultdict(list)
region_states_map = defaultdict(list)
region_nations_map = defaultdict(list)

for s in states:
    states_by_nation[s["nation_id"]].append(s)

for c in cities:
    cities_by_state[c["state_id"]].append(c)

for e in nation_eth:
    eth_by_nation[e["nation_id"]].append(e)

for s in second_nations:
    second_by_nation[s["nation_id"]].append(s)

for r in region_states:
    region_states_map[r["region_id"]].append(r["state_id"])

for r in region_nations:
    region_nations_map[r["region_id"]].append(r["nation_id"])

# ---------------- ROOT ----------------
root = ET.Element("WORLD", {
    "id": world["id"],
    "name": world["name"],
    "version": world["version"],
    "timestamp": world["timestamp"],
})

# ---------------- ETHNICITIES ----------------
eth_root = ET.SubElement(root, "ETHNICITIES")
for e in ethnicities:
    ET.SubElement(eth_root, "ETHNICITY", e)

# ---------------- CONTINENTS ----------------
cont_root = ET.SubElement(root, "CONTINENTS")

continent_map = defaultdict(list)
for n in nations:
    continent_map[n["continent_id"]].append(n)

for cont in continents:
    cont_el = ET.SubElement(cont_root, "CONTINENT", {
        k: cont[k] for k in cont if k != "id"
    })
    cont_el.set("id", cont["id"])

    nations_el = ET.SubElement(cont_el, "NATIONS")

    for n in continent_map.get(cont["id"], []):
        n_el = ET.SubElement(nations_el, "NATION", {
            k: n[k] for k in n if k not in ["id", "continent_id"]
        })
        n_el.set("id", n["id"])

        # ETHN_PCTS
        ethn_el = ET.SubElement(n_el, "ETHN_PCTS")
        for e in eth_by_nation.get(n["id"], []):
            ET.SubElement(ethn_el, "ETHN_PCT", e)

        # SECOND NATIONS
        sec_el = ET.SubElement(n_el, "SECOND_NATIONS")
        for s in second_by_nation.get(n["id"], []):
            ET.SubElement(sec_el, "SECOND_NATIONS", {
                "id": s["second_nation_id"],
                "pct": s["pct"],
                "use_name": s["use_name"],
            })

        # STATES
        states_el = ET.SubElement(n_el, "STATES")
        for s in states_by_nation.get(n["id"], []):
            s_el = ET.SubElement(states_el, "STATE", {
                k: s[k] for k in s if k not in ["id", "nation_id"]
            })
            s_el.set("id", s["id"])

            cities_el = ET.SubElement(s_el, "CITIES")
            for c in cities_by_state.get(s["id"], []):
                ET.SubElement(cities_el, "CITY", c)

# ---------------- REGIONS ----------------
reg_root = ET.SubElement(root, "REGIONS")

for r in regions:
    r_el = ET.SubElement(reg_root, "REGION", {
        k: r[k] for k in r if k != "id"
    })
    r_el.set("id", r["id"])

    rs_el = ET.SubElement(r_el, "REGION_STATES")
    for sid in region_states_map.get(r["id"], []):
        ET.SubElement(rs_el, "REGION_STATE", {"id": sid})

    rn_el = ET.SubElement(r_el, "REGION_NATIONS")
    for nid in region_nations_map.get(r["id"], []):
        ET.SubElement(rn_el, "REGION_NATION", {"id": nid})

# ---------------- WRITE ----------------
tree = ET.ElementTree(root)
ET.indent(tree, space="  ")
tree.write(OUTPUT_XML, encoding="utf-8", xml_declaration=True)

print("Import complete.")