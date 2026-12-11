/*
 * FILE GUIDE — berthSource.js
 * What this is: Decide which identity mark a berth Source cell should show.
 * What the user sees: Tournament logo when one exists, else its league logo.
 * API endpoints: None; pure row-shape selection
 */

/**
 * Return the best available source identity for a berth row.
 *
 * ``'tournament'`` only wins when the tournament payload actually resolved a
 * logo; otherwise a cloned tournament source should fall back to its league
 * mark rather than showing an empty tournament tile (SIM-479).
 */
export function berthSourceKind(row) {
  if (row?.source_tournament && !row.source_tournament.logo_missing) {
    return 'tournament'
  }
  if (row?.source_league) {
    return 'league'
  }
  if (row?.source_tournament_id) {
    return 'tournament_link'
  }
  return 'text'
}
