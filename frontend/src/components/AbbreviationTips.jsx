/*
 * FILE GUIDE — AbbreviationTips.jsx
 * What this is: Compact row of abbreviation labels with HelpTip buttons.
 * What the user sees: Hover/focus ? tips for opaque column and mode shorthand.
 * API endpoints: None
 */
import { HelpTip } from './AuthoringKit.jsx'

/**
 * Render a legend of abbreviation HelpTips. Empty items are skipped.
 */
export default function AbbreviationTips({ items = [], className = '' }) {
  const visible = items.filter((item) => item?.label && item?.tip)
  if (!visible.length) {
    return null
  }

  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-muted ${className}`}>
      {visible.map((item) => (
        <span key={item.label} className="inline-flex items-center gap-1">
          <span className="font-semibold uppercase tracking-[0.14em]">{item.label}</span>
          <HelpTip content={item.tip} label={`About ${item.label}`} />
        </span>
      ))}
    </div>
  )
}
