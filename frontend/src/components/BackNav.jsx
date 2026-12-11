/*
 * FILE GUIDE — BackNav.jsx
 * What this is: Shared history Back control for detail pages (SIM-444).
 * What the user sees: A Back button that returns to the previous in-app route,
 *   or a configured fallback when there is no SPA history (fresh tab / deep link).
 * API endpoints: None
 */
import { useNavigate, useLocation } from 'react-router-dom'

/**
 * True when React Router has an in-app previous entry we can pop to.
 * Fresh tabs / direct loads use location.key === "default".
 */
function hasInAppHistory(location) {
  return Boolean(location?.key) && location.key !== 'default'
}

/**
 * History Back with optional fallback route (dark-mode token styles).
 */
export default function BackNav({
  fallbackTo = null,
  label = 'Back',
  className = '',
}) {
  const navigate = useNavigate()
  const location = useLocation()
  const canGoBack = hasInAppHistory(location)

  if (!canGoBack && !fallbackTo) {
    return null
  }

  const handleClick = () => {
    if (canGoBack) {
      navigate(-1)
      return
    }
    if (fallbackTo) {
      navigate(fallbackTo)
    }
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      className={
        className ||
        'rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40'
      }
      aria-label={label}
    >
      ← {label}
    </button>
  )
}
