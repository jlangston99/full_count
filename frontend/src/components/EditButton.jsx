/*
 * FILE GUIDE — EditButton.jsx
 * What this is: A styled link button that navigates to an edit screen for an entity.
 * What the user sees: An "Edit" link on league, team, player, or tournament detail pages.
 * API endpoints: None; navigation only (target route loads its own data).
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

// --- Section: Style tokens ---

// --- Section: Constants ---
const baseClass =
  'inline-flex border border-link bg-paper-raised font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep'

const compactClass =
  'border border-link bg-paper-raised px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-link transition hover:bg-paper-deep'

// --- Section: Edit button component ---
/**
 * Link styled as an edit action. `compact` uses a smaller size for tight table rows.
 */
function EditButton({ to, compact = false, onClick, className = '', label = 'Edit' }) {
  return (
    <Link
      to={to}
      onClick={onClick}
      className={`${compact ? compactClass : `${baseClass} px-3 py-2 text-xs`} ${className}`.trim()}
    >
      {label}
    </Link>
  )
}

export default EditButton
