# Super Test — Play-While-Test Guide

**Epic:** [SIM-386](https://baseballsimgame.atlassian.net/browse/SIM-386) · **Phase 7:** [SIM-393](https://baseballsimgame.atlassian.net/browse/SIM-393)  
**Full matrix + season scripts:** [super-test-coverage.md](super-test-coverage.md)

Play the Super Test save for fun. Use this page as the short companion; open the coverage doc only when you need the full matrix or a season script.

**Horizon:** seasons **2000–2004** (≤5 years). Do not rewrite the template mid-run unless authorship itself is wrong — file bugs with season / date / competition.

---

## Start

1. **New Game** → **Super Test Template** (builtin `super-test`).
2. Pick a favorite club. Play normally — standings, boxes, trades, whatever you enjoy.
3. Keep this guide (or the print tick card in the coverage doc) on a side monitor.
4. At each calendar gate below, glance once and tick pass/fail.
5. Fail = bug with season, phase, competition, and matrix ID (e.g. `G-12`, `P-03`).

---

## What to watch each year

| Window | One glance | Why it matters |
|--------|------------|----------------|
| Offseason open | Prior promo/rel moves landed | Structure labs (S-*) |
| Intl phases | Cups advance; WBC path in rare years | I-* |
| League | Zones on flat + imbalanced ladders | S-01–S-04 |
| Postseason I | Lab playoff shapes match design | P-* |
| GAC | `/gac-qualifiers` fills; note any `backfilled` | G-* |
| Offseason close | Moves applied; next season ready | S-05–S-08 |

Full per-season scripts (Smoke → Recipe matrix → Structure stress → Regression → Quadrennial) live in **§B** of the coverage doc. Use those when a year needs a deeper pass.

---

## Year themes (cheat sheet)

| Season | Theme | Must-not-miss |
|--------|-------|---------------|
| **2000** | Smoke the spine | Eight Top clubs present; at least one multi-stage cup; baseline playoffs + GAC |
| **2001** | Recipes + backfill | Every GAC recipe kind evidenced; at least one `backfilled` spot |
| **2002** | Structure after churn | No orphan divisions after two promo cycles; optional youth |
| **2003** | Regression | Quiet year — retick annual paths; note wizard confusion for tooltips |
| **2004** | Rare intl | WBC (and Olympics if authored); club GAC still healthy same year |

If WBC/Olympics first-fire year differs, retarget the rare-cycle checks inside the five-season window — keep one “rare intl” season.

---

## When something looks wrong

1. Note **season**, **calendar phase**, **competition** (league / tournament abbr).
2. Match the closest matrix ID in [super-test-coverage.md](super-test-coverage.md) §A.
3. File a bug — do **not** hand-edit the live Super Test world to “make the tick pass” unless the fixture itself was authored wrong.
4. After the run, optional **Save as Template** only for intentional authorship fixes.

---

## Authoring while you play

Super Test exists partly because Create League / Create Tournament fields can be opaque. If a wizard control confuses you:

- Check the **?** tip on the label (high-traffic Super Test fields were clarified in SIM-393).
- Longer explainers stay in the page **Help** panels.
- Remaining unclear spots are inventoried in coverage **§F** and filed toward [SIM-372](https://baseballsimgame.atlassian.net/browse/SIM-372).

---

## Exit

Checklist complete (~5 seasons) → optional Save as Template → you’re done. Epic children stay in UAT until you move them; agents never mark Done.
