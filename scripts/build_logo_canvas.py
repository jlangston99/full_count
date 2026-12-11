"""
================================================================================
FILE GUIDE — build_logo_canvas.py (renders the logo inventory canvas)
================================================================================

Reads the rows produced by scripts/logo_inventory.py and writes the Cursor
canvas that displays them, embedding the data inline (canvases cannot fetch).

Run from repo root, after logo_inventory.py has been updated:
    .\\.venv\\Scripts\\python scripts/build_logo_canvas.py

Regenerate whenever static/logos changes, so the canvas does not drift from
what is actually on disk.
================================================================================
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANVAS_PATH = Path(
    r"C:\Users\jackl\.cursor\projects\c-dev-new-ootp-game\canvases\logo-library-inventory.canvas.tsx"
)


def load_inventory():
    sys.path.insert(0, str(ROOT))
    sys.argv = ["logo_inventory"]
    spec = importlib.util.spec_from_file_location("li", ROOT / "scripts" / "logo_inventory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    gazetteer = module.load_gazetteer()
    rows = []
    for folder in ("teams", "leagues", "tournaments", "trophies"):
        rows.extend(module.build_rows(folder, gazetteer))
    return module, rows


def main() -> int:
    module, rows = load_inventory()

    data = [
        [
            row["Team Name"],
            row["Nickname"],
            row["City"],
            row["Country"],
            row["Logo Type"],
            row["Folder"],
            row["Source"],
            row["File"],
        ]
        for row in rows
    ]

    # The template supplies the enclosing brackets, so drop the ones json.dumps
    # puts around the outer list or the rows end up nested one level too deep.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ","))[1:-1]
    # Break the single huge line so the file stays readable in an editor.
    payload = payload.replace("],[", "],\n  [")

    tsx = TEMPLATE.replace("__ROWS__", payload)
    CANVAS_PATH.parent.mkdir(parents=True, exist_ok=True)
    CANVAS_PATH.write_text(tsx, encoding="utf-8")
    print(f"Wrote {len(data)} rows to {CANVAS_PATH}")
    return 0


TEMPLATE = r'''import {
  Callout,
  Card,
  CardBody,
  CardHeader,
  Divider,
  H1,
  H2,
  Pill,
  Row,
  Stack,
  Stat,
  Table,
  Text,
  TextInput,
  useHostTheme,
} from "cursor/canvas";
import { useMemo, useState } from "react";

// [name, nickname, city, country, logoType, folder, source, file]
type LogoRow = [string, string, string, string, string, string, string, string];

const ROWS: LogoRow[] = [
  __ROWS__
];

const FOLDERS = ["teams", "leagues", "tournaments", "trophies"] as const;
const VARIANT_ORDER = [
  "main",
  "home",
  "away",
  "small",
  "small_home",
  "small_away",
  "insig",
  "insig_home",
  "insig_away",
  "wordmark",
  "wordmark_home",
  "wordmark_away",
  "alt",
  "alt_home",
  "alt_away",
  "throwback",
  "throwback_home",
  "throwback_away",
  "trophy",
];

type Entity = {
  name: string;
  nickname: string;
  city: string;
  country: string;
  folder: string;
  source: string;
  types: string[];
  files: number;
};

// The game's matcher is accent-insensitive, and the library spells the same
// club both ways (Chiriquí_federales for the main, chiriqui_federales_small
// for the rest). Fold accents before keying or one team splits into two rows.
function entityKey(folder: string, name: string): string {
  return `${folder}::${name.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()}`;
}

function groupEntities(rows: LogoRow[]): Entity[] {
  const map = new Map<string, Entity>();
  for (const [name, nickname, city, country, type, folder, source] of rows) {
    const key = entityKey(folder, name);
    let entry = map.get(key);
    if (!entry) {
      entry = { name, nickname, city, country, folder, source, types: [], files: 0 };
      map.set(key, entry);
    }
    entry.types.push(type);
    entry.files += 1;
  }
  return [...map.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function CoverageBar({
  label,
  held,
  total,
}: {
  label: string;
  held: number;
  total: number;
}) {
  const theme = useHostTheme();
  const pct = total === 0 ? 0 : Math.round((held / total) * 100);
  return (
    <Row gap={12} align="center">
      <Text tone="secondary" size="small" style={{ width: 92, flexShrink: 0 }}>
        {label}
      </Text>
      <div
        style={{
          flex: 1,
          height: 6,
          background: theme.fill.tertiary,
          borderRadius: 3,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            width: `${pct}%`,
            height: "100%",
            background: pct === 100 ? theme.accent.primary : theme.fill.primary,
          }}
        />
      </div>
      <Text size="small" tone="secondary" style={{ width: 78, flexShrink: 0, textAlign: "right" }}>
        {held}/{total} · {pct}%
      </Text>
    </Row>
  );
}

export default function LogoLibraryInventory() {
  const theme = useHostTheme();
  const [folder, setFolder] = useState<string>("teams");
  const [query, setQuery] = useState("");

  const entities = useMemo(() => groupEntities(ROWS), []);
  const teamEntities = useMemo(() => entities.filter((e) => e.folder === "teams"), [entities]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return ROWS.filter((row) => {
      if (row[5] !== folder) return false;
      if (!needle) return true;
      return [row[0], row[1], row[2], row[3], row[7]].some((field) =>
        field.toLowerCase().includes(needle),
      );
    });
  }, [folder, query]);

  const counts = useMemo(() => {
    const byFolder = new Map<string, number>();
    for (const row of ROWS) byFolder.set(row[5], (byFolder.get(row[5]) ?? 0) + 1);
    return byFolder;
  }, []);

  const variantCoverage = useMemo(() => {
    return ["main", "small", "insig", "wordmark", "alt", "throwback", "home", "away"].map((variant) => ({
      variant,
      held: teamEntities.filter((e) => e.types.includes(variant)).length,
    }));
  }, [teamEntities]);

  const seededTeams = teamEntities.filter((e) => e.source === "seeded").length;
  const countries = new Set(teamEntities.map((e) => e.country).filter(Boolean)).size;

  const richest = useMemo(
    () =>
      [...teamEntities]
        .filter((e) => e.files >= 3)
        .sort((a, b) => b.files - a.files || a.name.localeCompare(b.name)),
    [teamEntities],
  );

  const mainOnly = useMemo(
    () => teamEntities.filter((e) => e.files === 1 && e.types[0] === "main"),
    [teamEntities],
  );

  return (
    <Stack gap={20} style={{ padding: 24, maxWidth: 1180 }}>
      <Stack gap={6}>
        <H1>Logo library inventory</H1>
        <Text tone="secondary">
          Every PNG in `static/logos`, resolved to a team, league or tournament. Identity for
          seeded clubs comes from `backend/seed_data.py`; the rest is parsed from the filename
          with country filled in from the OOTP gazetteer in `data/csv`.
        </Text>
      </Stack>

      <Row gap={28} wrap>
        <Stat value={ROWS.length} label="Logo files" />
        <Stat value={entities.length} label="Distinct entities" />
        <Stat value={`${seededTeams}/80`} label="Seeded teams covered" tone="success" />
        <Stat value={countries} label="Countries" />
        <Stat value={mainOnly.length} label="Teams with only a main mark" tone="warning" />
      </Row>

      <Divider />

      <Stack gap={10}>
        <H2>Variant coverage across {teamEntities.length} teams</H2>
        <Text tone="secondary" size="small">
          How many teams hold each variant. `main` is the full-size mark, `small` the scoreboard
          mark, `insig` the cap insignia, `wordmark` the text lockup, `alt` an
          alternate current mark, `throwback` a historical mark. `home` / `away`
          tag a mark for that venue and can combine with a type (`wordmark_away`).
        </Text>
        <Stack gap={8} style={{ marginTop: 4 }}>
          {variantCoverage.map((entry) => (
            <div key={entry.variant}>
              <CoverageBar
                label={entry.variant}
                held={entry.held}
                total={teamEntities.length}
              />
            </div>
          ))}
        </Stack>
      </Stack>

      {mainOnly.length > 0 && (
        <Callout tone="warning" title={`${mainOnly.length} teams have a main logo and nothing else`}>
          These render fine on a team page but fall back to the full-size art anywhere a small
          mark is expected (standings, scoreboards, schedule rows). The list is below.
        </Callout>
      )}

      {mainOnly.length > 0 && (
        <Card>
          <CardHeader trailing={`${mainOnly.length} teams`}>
            Teams with only a main mark
          </CardHeader>
          <CardBody style={{ padding: 0 }}>
            <Table
              headers={["Team", "Nickname", "City", "Country"]}
              rows={mainOnly.map((entry) => [
                entry.name,
                entry.nickname || <Text tone="quaternary">—</Text>,
                entry.city || <Text tone="quaternary">—</Text>,
                entry.country,
              ])}
              striped
              framed={false}
              stickyHeader
              style={{ maxHeight: 360 }}
            />
          </CardBody>
        </Card>
      )}

      <Stack gap={10}>
        <H2>Browse all files</H2>
        <Row gap={8} align="center" wrap>
          {FOLDERS.map((name) => (
            <span key={name}>
              <Pill active={folder === name} onClick={() => setFolder(name)}>
                {name} · {counts.get(name) ?? 0}
              </Pill>
            </span>
          ))}
          <div style={{ flex: 1, minWidth: 200 }}>
            <TextInput
              value={query}
              onChange={setQuery}
              placeholder="Filter by team, city, country or filename"
            />
          </div>
        </Row>

        <Table
          headers={["Team Name", "Nickname", "City", "Country", "Logo Type"]}
          rows={visible.map((row) => [
            row[0],
            row[1] || <Text tone="quaternary">—</Text>,
            row[2] || <Text tone="quaternary">—</Text>,
            row[3] || <Text tone="quaternary">—</Text>,
            <Text
              size="small"
              style={{ color: row[4] === "main" ? theme.text.primary : theme.text.secondary }}
            >
              {row[4]}
            </Text>,
          ])}
          columnAlign={["left", "left", "left", "left", "right"]}
          striped
          stickyHeader
          style={{ maxHeight: 520 }}
          emptyMessage={`No files match "${query}"`}
        />
        <Text tone="tertiary" size="small">
          Showing {visible.length} of {counts.get(folder) ?? 0} files in `static/logos/{folder}`.
        </Text>
      </Stack>

      {richest.length > 0 && (
        <Card>
          <CardHeader trailing={`${richest.length} teams`}>
            Teams with a full brand set (3+ marks)
          </CardHeader>
          <CardBody style={{ padding: 0 }}>
            <Table
              headers={["Team", "Country", "Marks held", "Files"]}
              rows={richest.map((entry) => [
                entry.name,
                entry.country,
                [...new Set(entry.types)]
                  .sort((a, b) => VARIANT_ORDER.indexOf(a) - VARIANT_ORDER.indexOf(b))
                  .join(", "),
                entry.files,
              ])}
              columnAlign={["left", "left", "left", "right"]}
              framed={false}
              striped
            />
          </CardBody>
        </Card>
      )}
    </Stack>
  );
}
'''


if __name__ == "__main__":
    raise SystemExit(main())
