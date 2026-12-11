/*
 * FILE GUIDE — authoringChrome.js
 * What this is: Shared class helpers for authoring chrome buttons/links.
 * What the user sees: Consistent create/clone/save/delete action styling.
 * API endpoints: None
 */

function joinClasses(...values) {
  return values.filter(Boolean).join(' ')
}

/** Shared authoring chrome button shape (SIM-426). */
export const AUTHORING_CHROME_BASE =
  'inline-flex items-center justify-center border font-semibold uppercase transition disabled:cursor-not-allowed disabled:opacity-60'

export const AUTHORING_CHROME_SIZES = {
  md: 'px-3 py-2 text-xs tracking-[0.2em]',
  lg: 'min-h-12 px-6 py-3.5 text-sm tracking-[0.15em]',
  xl: 'min-h-16 px-10 py-5 text-base tracking-[0.12em]',
}

export const AUTHORING_CHROME_TONES = {
  create: 'border-success/40 bg-success-soft text-success hover:border-success',
  clone: 'border-teal/40 bg-teal-soft text-teal hover:border-teal',
  restart: 'border-warning/40 bg-warning-soft text-warning hover:border-warning',
  delete: 'border-danger/40 bg-danger-soft text-danger hover:border-danger',
  save: 'border-link bg-link text-paper-raised hover:brightness-110',
  view: 'border-navy/50 bg-navy text-paper-raised hover:brightness-110',
  default: 'border-rule bg-paper-raised text-ink hover:border-rule-strong hover:bg-paper-deep',
}

/**
 * Class string for chrome actions (buttons or Links).
 */
export function authoringChromeClass(tone = 'default', className = '', size = 'md') {
  return joinClasses(
    AUTHORING_CHROME_BASE,
    AUTHORING_CHROME_SIZES[size] || AUTHORING_CHROME_SIZES.md,
    AUTHORING_CHROME_TONES[tone] || AUTHORING_CHROME_TONES.default,
    className,
  )
}
