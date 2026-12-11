# Logo Library Audit

Snapshot of the source logo archive in OneDrive, measured against the naming spec in [logos.md](logos.md).

- **Audited:** 2026-08-22
- **Source:** `C:\Users\jackl\OneDrive\Documents\Out of the Park Developments\logos`
- **Target:** `C:\dev\new-ootp-game\static\logos`

> This is a point-in-time report, not a spec. [logos.md](logos.md) remains the authority on naming and resolution. Re-run the methodology at the bottom to refresh these numbers.

---

## Headline

The OneDrive tree holds **133,354 files**, but most of that is uniform art. After excluding the uniform folders, the **logo pool is 51,942 files / 2.53 GB** — this includes the 118 mascot-theme folders (`bird hawk falcon eagle`, `mammal bears`, `tribal`, …), which hold finished team marks filed by mascot rather than by team name.

Of that pool:

- **25.0%** are properly named
- **33.6%** are correctly formatted but missing hex colors — the largest and cheapest win
- **41.4%** are improperly named
- **7,499 files** are byte-identical redundant copies (283.5 MB)

---

## What is actually in the tree

| Bucket | Files | Counted as logos? |
|--------|-------|-------------------|
| `! custom uniforms` | 63,297 | No — uniform art |
| `zzz todo` | 37,973 | Yes — flat dump, mixed |
| `! jerseys` | 6,290 | No |
| `! ballcaps` | 4,343 | No |
| `! pants` / `! socks` / `! jersey_fonts` | 1,983 | No |
| **118 mascot-theme folders** | **4,068** | **Yes** |
| `!! LOCATION NICKNAME` | 3,134 | Yes |
| `!! NICKNAME` | 2,668 | Yes |
| `!! LOCATION` | 1,241 | Yes |
| `!! LEAGUES` | 494 | Yes |
| `!A` – `!Z`, `!@#$` | ~7,100 | Yes |
| `zzz toBeReviewed` / `zzz toBePNGed` | 103 | Yes |

**Logo pool analysed: 51,942.** Also found: **5,480 uniform/cap/sock/jersey files misfiled** into the logo folders (identified by `jersey_`, `socks_`, `caps_` filename prefixes).

---

## Naming compliance

| Category | Files | Share |
|----------|-------|-------|
| **Properly named — main** (`city_nick_hex_hex`) | 5,409 | 10.4% |
| **Properly named — variant** (`_small`, `_insig`, `_wordmark`, `_wm`) | 7,577 | 14.6% |
| **Missing colors only** (clean name, no hex) | 17,476 | 33.6% |
| **Improperly named** | 21,480 | 41.4% |

### Why files fail

Flags overlap, so these sum to more than 21,480.

| Problem | Files | Example |
|---------|-------|---------|
| Year/era in the name | 7,657 | `chicago_cubs_1937-1940.png` |
| Spaces instead of underscores | 6,627 | `montana grizzlies.png` |
| Single-token name | 4,900 | `seals.png`, `dragons.png` |
| SportsLogos.net `_a` / `_w` / `^a` suffix | 4,127 | `michigan_state_spartans_2010-pres^w.png` |
| Three or more hex groups | 2,055 | `black_sox_010101_FFFFFF_FFFFFF_010101_…png` |
| `(1)` / `Copy of` / ` - Copy` marker | 1,698 | `los_angeles_angels_1 (1).png` |
| `.svg` left in the stem | 650 | `Toledo_Mud_Hens_logo.svg.png` |
| Exactly one hex group | 56 | — |
| Not a PNG | 63 | 56 `.webp`, 6 `.jpg`, 1 `.gif` |

The three-or-more-hex case is worth calling out: [logos.md](logos.md) now reads hex groups **first to last** (unique, cap of four). When this audit ran, the resolver used the **last two** groups, so these files resolved with the wrong colors rather than failing outright.

### The 17,476 near-misses

These already have clean `city_nickname` underscore names with no junk markers — they only need hex appended. They load in the game today, but with SHA1 fallback colors instead of brand colors.

```text
baltimore_brigade.png
wabash_warriors.png
Martinsville_Astros.png
```

---

## The mascot-theme folders

**4,068 files across 118 folders.** These are worse-named than the archive average, but they are not disposable clip art — nearly a thousand are finished, spec-compliant team marks that happen to be filed by mascot instead of by team.

| Category | Files | Share of theme folders |
|----------|-------|------------------------|
| Properly named — main | 305 | 7.5% |
| Properly named — variant | 690 | 17.0% |
| Missing colors only | 854 | 21.0% |
| Improperly named | 2,219 | 54.5% |

Within the theme folders: 891 files carry valid hex pairs, 707 carry variant suffixes, 1,077 have era strings, 386 have spaces, 183 are single-token, and 175 carry copy markers.

Largest theme folders and how they score:

| Folder | Files | Good main | Variant | No color | Improper |
|--------|-------|-----------|---------|----------|----------|
| `bird hawk falcon eagle` | 233 | 17 | 26 | 48 | 142 |
| `mammal dog` | 137 | 5 | 11 | 18 | 103 |
| `mammal bears` | 134 | 11 | 12 | 20 | 91 |
| `mammal horse camel llama` | 116 | 4 | 9 | 22 | 81 |
| `mammal wolf fox coyote` | 101 | 4 | 22 | 32 | 43 |
| `tribal` | 97 | 8 | 12 | 23 | 54 |
| `shapes` | 95 | 6 | 26 | 20 | 43 |
| `claw paw` | 89 | 3 | 3 | 7 | 76 |
| `cats bob wild bear` | 84 | 2 | 2 | 4 | 76 |

The improper share is driven by stock-art filenames like `Celtic-Griffin-Symbol-500x281.png` that never got renamed after download. Folders like `claw paw` and `cats bob wild bear` are almost entirely raw source art; `mammal wolf fox coyote` and `shapes` are mostly named team marks.

**These folders are also heavily redundant** — see below.

---

## Duplicates

Detected by MD5 content hash across the logo pool (size-bucketed first).

| Metric | Value |
|--------|-------|
| Duplicate sets | 5,691 |
| Files involved | 13,190 |
| Redundant copies (deletable) | 7,499 |
| Wasted disk | 283.5 MB |
| Sets where copies have **different** filenames | 2,991 |
| Sets spanning **multiple** folders | 4,353 |
| Sets involving a **theme folder** | 1,218 |
| Largest single set | 12 copies |

Three distinct causes:

1. **Same art, different names** — the descriptive filename and a personal shorthand both survived. `san_francisco_miners_A50032_000000_….png` is byte-identical to `sf red black.png` and `overlay sf red black.png`.
2. **Same art, multiple folders** — a file was filed into `zzz todo` *and* `!! LOCATION NICKNAME` *and* the matching letter folder.
3. **Theme folders as a second index** — including them added 4,068 files but **1,367 additional redundant copies**, so roughly a third of theme-folder content already exists elsewhere in the archive under a different filing.

Because 2,991 sets have differing names, filename-based dedupe is not sufficient. Any cleanup must hash contents.

---

## Logos per entity

Grouped by normalized entity key (variant suffix, hex, era, copy markers, and index digits stripped): **22,102 distinct keys covering 45,487 files**.

| Files per entity | Entities |
|------------------|----------|
| 1 | 14,726 |
| 2 | 3,572 |
| 3 | 1,301 |
| 4 | 681 |
| 5–9 | 1,330 |
| 10–19 | 336 |
| 20+ | 156 |

**1,822 entities have more than four files.** The extremes are franchises with long visual histories:

| Entity | Files |
|--------|-------|
| `unnamed_sponsor` | 92 |
| `milwaukee_brewers` | 83 |
| `san_diego_padres` | 63 |
| `los_angeles_angels` | 60 |
| `seattle_mariners` | 56 |
| `arkansas_razorbacks` | 49 |
| `arizona_diamondbacks` | 48 |
| `army_black_knights` | 46 |
| `houston_astros` | 42 |
| `cincinnati_reds` | 42 |

`unnamed_sponsor` at 92 is a naming failure, not one entity — those files need identifying before anything else can be done with them.

Note that the game's variant system only consumes four slots per entity (`main`, `small`, `insig`, `wordmark`). Everything beyond that is an alternate to choose between, not something the resolver can use.

---

## Competition logos (leagues, cups, tournaments)

**1,485 files** match competition keywords.

| Type | Files |
|------|-------|
| League | 1,051 |
| Governing body (federation / association / confederation) | 195 |
| Conference | 120 |
| Cup | 53 |
| Championship / tournament | 47 |
| Series / division / premier | 18 |
| Trophy | 1 |

Two problems:

**They are not filed together.** Only **371 of the 1,485** live in `!! LEAGUES`; the other 1,114 are loose in team, letter, and theme folders. (`!! LEAGUES` holds 494 files in total, so it is not even exclusively competition art.)

**`!! LEAGUES` is the worst-named folder in the archive** — 10 valid mains, 8 valid variants, 258 missing colors, 216 improper. Almost nothing carries the abbreviation token the spec requires:

```text
Required:    <League_Name>_<ABBR>_<hexPrimary>_<hexSecondary>.png
In game:     african_baseball_confederation_ABC_C8102E_00843D.png   resolves
In OneDrive: American_H_Baseball_League.png                         never resolves
```

Most-duplicated competitions: `american_baseball_association` (15), `american_league` (13), `american_baseball_league` (11), `big_ten_conference` (9), `north_american_baseball_league` (9).

---

## Overlap with the live game folder

Matched by normalized entity key against `static/logos`.

| Folder | Game entities | Found in library | Library files for them |
|--------|---------------|------------------|------------------------|
| `teams` | 138 | 110 | 674 |
| `leagues` | 23 | **1** | 1 |
| `nations` | 260 | 12 | 15 |
| `tournaments` | 18 | 6 | 7 |

Three takeaways:

- **Teams are well covered** — roughly 6.1 alternate marks per matched team available to swap in. Adding the theme folders lifted this from 599 to 674 candidate files.
- **Leagues match essentially nothing** (1 of 23), entirely because of the `_ABBR_` gap described above. Fixing league naming in OneDrive would immediately connect the game's leagues to ~1,485 candidate files.
- **Nations exist only in the game repo.** The library has almost no national-team art, so `static/logos/nations/` (358 files) is the one asset set with no upstream backup.

---

## Other findings

**`zzz todo` is where the mess concentrates.** A flat 37,973-file dump with zero subfolders, holding the largest share of the analysed logo pool — roughly 13,000 missing-color files and 11,000 improper ones. It still mixes jerseys, socks, and caps in by filename prefix.

**`zzz toBeReviewed` is a cricket import.** 101 files, mostly IPL / CPL / The Hundred / MLC / Big Bash marks. 63 of the 101 are not PNGs — this one folder accounts for most of the `.webp` problem.

**File health.** 504 files under 2 KB (likely broken or placeholder), 59 over 1 MB, zero empty files.

**Structure drift.** `!! LOCATION` has 12 subfolders (`arizona`, `boston`, `athens`, …) even though the workflow in [logos.md](logos.md) requires flat folders.

**Doc gap (closed in SIM-483).** At audit time `static/logos/trophies/` was not listed in [logos.md](logos.md). It now is: 15 files at this pass, including per-event art (`world_cup.png`, `global_assembly_of_champions.png`, `the_euro™.png`, …) plus category fallbacks, resolved by `backend/team_profile.py`.

---

## Cleanup priorities

Ordered by value per unit of effort.

Items 1, 2 and 4 are handled by the [logo dedupe reviewer](logo-dedupe-reviewer.md) (`.\scripts\review-logos.ps1`).

1. **Dedupe by content hash** — 7,499 files, 284 MB. Note that most of these are *deliberate tags*, not waste: the same mark filed under `!L` and `!A` is doing real work in both places. The reviewer only proposes deleting extra copies within a single folder, and puts the rest in front of you. Expect ~1,200 sets to resolve as theme-folder copies of art filed elsewhere.
2. **Append colors to the 17,476 near-misses** — turns a third of the library from fallback colors into brand colors without touching names. The reviewer's rename helper samples the two dominant colors straight off the artwork.
3. **Fix league naming** — insert `_ABBR_` tokens on the 1,485 competition files and consolidate the 1,114 loose ones into `!! LEAGUES`. Unblocks the game's leagues, which currently match one file.
4. **Harvest the theme folders** — 995 files there are already spec-compliant and 854 more need only colors. Cross-filing them by team name would surface art that no name-based search can currently find.
5. **Normalize the 6,627 space-named files** — mechanical space-to-underscore conversion.
6. **Strip era and `_a` / `_w` suffixes** — ~11,800 files, but needs care since the suffix often distinguishes genuine alternates.
7. **Triage `zzz todo`** — sort the uniform-prefixed files out first to shrink it.
8. **Convert the 63 non-PNG files**, mostly in `zzz toBeReviewed`.

### Agreed working constraint

Cleanup runs **in place against the OneDrive library**, and every pass must produce a **dry-run report first** for review before any file is renamed, moved, or deleted.

This is enforced by [`apply.py`](../scripts/logo_review/apply.py): dry-run is the default, deletions move files into `.logo_review/_trash/` rather than unlinking them, every run writes a reversible undo manifest, and a last-copy guard refuses any deletion that would remove the final copy of an image.

---

## Methodology

To reproduce these numbers, the analysis:

1. Enumerated the OneDrive tree recursively.
2. Excluded only the uniform folders: `! custom uniforms`, `! jerseys`, `! ballcaps`, `! pants`, `! socks`, `! jersey_fonts`. The 118 mascot-theme folders are **included** in the logo pool.
3. Excluded files whose names begin with `jersey`, `jerseys`, `socks`, `caps`, `ballcap`, `pants`, or `uniform`.
4. Kept image extensions only (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`, `.jfif`).
5. Classified each stem: trailing hex groups matching `^[0-9A-Fa-f]{6}$`, variant suffix `_(small|insig|wordmark|wm)`, and junk flags (spaces, `.svg`, `(n)`, `Copy of`, ` - Copy`, era patterns, `_a` / `_w` suffixes).
6. Hashed duplicates with MD5, bucketing by byte length first to avoid hashing unique files.
7. Derived entity keys by iteratively stripping variant suffixes, hex groups, era patterns, copy markers, and trailing index digits.

The entity-key normalization is a heuristic. It will merge a few genuinely distinct entities and split a few that should match, so per-entity counts are approximate. The file counts and duplicate counts are exact.

---

## Related

- [logo-dedupe-reviewer.md](logo-dedupe-reviewer.md) — the tool that works through these findings
- [logos.md](logos.md) — naming spec, resolution, and workflow
- [seed-data.md](seed-data.md) — logo files section in SEED_DATA
- [dev-setup.md](dev-setup.md) — OneDrive pitfalls, static origin
