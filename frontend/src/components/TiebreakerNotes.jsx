/*
 * FILE GUIDE — TiebreakerNotes.jsx
 * What this is: Footer notes for standings / pool tables after a W-L tie.
 * What the user sees: Who was involved, which rule, and who won / lost / tied.
 * API endpoints: None; parent passes notes from explainStandingsTiebreakers.
 */

/**
 * React component: Tiebreaker Notes.
 */
function TiebreakerNotes({ notes = [] }) {
  if (!notes.length) {
    return null
  }

  return (
    <div className="space-y-1 border-t border-rule pt-3 text-xs text-ink-muted">
      <p className="font-semibold uppercase tracking-[0.16em] text-ink-faint">Tiebreakers</p>
      <ol className="list-decimal space-y-1 pl-4">
        {notes.map((note, index) => {
          const involved = (note.involved || []).map((club) => club.abbreviation).join(', ')
          return (
            <li key={`${note.criterion}-${involved}-${index}`}>
              {involved}. {note.criterion_label}: {note.result}
            </li>
          )
        })}
      </ol>
    </div>
  )
}

export default TiebreakerNotes
