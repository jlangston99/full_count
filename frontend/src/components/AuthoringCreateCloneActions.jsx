/*
 * FILE GUIDE — AuthoringCreateCloneActions.jsx
 * What this is: Create + Clone links for compact entity edit wizards (SIM-331 / SIM-426).
 * What the user sees: Create (green) and Clone (teal) side-by-side in an edit page header.
 */
import { Link } from 'react-router-dom'

import { authoringChromeClass } from '../lib/authoringChrome.js'

/**
 * Create (blank) and Clone (prefill from this record) entry points for an edit wizard.
 * Optional createLabel covers team "Add team" copy while keeping Clone shared.
 */
function AuthoringCreateCloneActions({
  createTo,
  cloneTo,
  createLabel = 'Create',
  cloneLabel = 'Clone',
  tone = null,
}) {
  return (
    <>
      <Link to={createTo} className={authoringChromeClass(tone || 'create')}>
        {createLabel}
      </Link>
      <Link to={cloneTo} className={authoringChromeClass(tone || 'clone')}>
        {cloneLabel}
      </Link>
    </>
  )
}

export default AuthoringCreateCloneActions
