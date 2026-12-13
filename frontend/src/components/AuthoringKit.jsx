/*
 * FILE GUIDE — AuthoringKit.jsx
 * What this is: Shared form controls for league/tournament authoring screens.
 * What the user sees: Inputs, selects, status banners, and section layouts.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Children, Component, createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'

import { CollapseToggle } from './CollapsibleSection.jsx'
import { authoringChromeClass } from '../lib/authoringChrome.js'
import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'
import { isDevToolsEnabled } from '../lib/devTools.js'
import { useDebouncedValue } from '../lib/useDebouncedValue.js'

/**
 * Join Classes.
 */
function joinClasses(...values) {
  return values.filter(Boolean).join(' ')
}

const AuthoringDensityContext = createContext('comfortable')

/**
 * Opt authoring screens into compact labels and tighter controls.
 * Other Field callers stay comfortable unless they pass density="compact".
 */
export function AuthoringDensity({ density = 'compact', children }) {
  return <AuthoringDensityContext.Provider value={density}>{children}</AuthoringDensityContext.Provider>
}

/**
 * Read the surrounding authoring density.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function useAuthoringDensity() {
  return useContext(AuthoringDensityContext)
}

/**
 * Shared input chrome. Padding follows compact density.
 */
function useControlClassName(extra = '') {
  const compact = useAuthoringDensity() === 'compact'
  return joinClasses(
    'w-full border border-rule bg-paper-raised text-sm text-ink outline-none transition placeholder:text-ink-faint focus:border-link focus:ring-1 focus:ring-link/30',
    compact ? 'px-1.5 py-1' : 'px-2 py-1.5',
    extra,
  )
}

/**
 * Two fields per row from the small breakpoint, three on wide screens.
 */
export function FieldGrid({ columns = 3, children, className = '' }) {
  const template =
    Number(columns) <= 2
      ? 'grid grid-cols-1 gap-2 sm:grid-cols-2'
      : 'grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3'
  return <div className={joinClasses(template, className)}>{children}</div>
}

/**
 * Short hover/focus tip. Keyboard-safe; bubble does not capture clicks.
 * Prefer this for “what is this?” copy; keep HelpCallout / HelpPanel for longer explainers.
 */
export function HelpTip({ content, label = 'More information' }) {
  const tipId = useId()
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!open) return undefined
    function onKeyDown(event) {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open])

  if (content == null || content === false || content === '') return null

  return (
    <span
      className="relative inline-flex shrink-0"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        data-testid="help-tip"
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? tipId : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={(event) => {
          event.preventDefault()
          event.stopPropagation()
          setOpen((current) => !current)
        }}
        onMouseDown={(event) => {
          // Avoid activating a wrapping <label> control when opening the tip.
          event.preventDefault()
          event.stopPropagation()
        }}
        className="inline-flex h-4 w-4 items-center justify-center rounded-full border border-rule bg-paper-raised text-[10px] font-semibold leading-none text-ink-faint transition hover:border-link hover:text-link focus:border-link focus:text-link focus:outline-none focus:ring-1 focus:ring-link/30"
      >
        ?
      </button>
      {open ? (
        <span
          id={tipId}
          role="tooltip"
          className="pointer-events-none absolute left-1/2 top-full z-50 mt-1.5 w-max max-w-[16rem] -translate-x-1/2 border border-rule bg-paper-raised px-2.5 py-1.5 text-left text-[11px] font-normal normal-case tracking-normal text-ink shadow-sm"
        >
          {content}
        </span>
      ) : null}
    </span>
  )
}

/**
 * React component: Field.
 */
export function Field({ label, hint = null, tip = null, className = '', density = null, children }) {
  const contextDensity = useAuthoringDensity()
  const compact = (density || contextDensity) === 'compact'
  return (
    <label
      className={joinClasses(compact ? 'block space-y-0.5' : 'block space-y-1', className)}
      data-density={compact ? 'compact' : 'comfortable'}
    >
      <div className="flex items-center justify-between gap-2">
        <span
          className={joinClasses(
            'inline-flex items-center gap-1',
            compact
              ? 'text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-faint'
              : 'text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint',
          )}
        >
          {label}
          {tip ? <HelpTip content={tip} label={`About ${label}`} /> : null}
        </span>
        {hint ? <span className="text-[10px] leading-4 text-ink-faint">{hint}</span> : null}
      </div>
      {children}
    </label>
  )
}

/**
 * React component: Text Input.
 */
export function TextInput({ className = '', disabled = false, ...props }) {
  const controlClassName = useControlClassName(
    joinClasses(disabled ? 'cursor-not-allowed opacity-50' : '', className),
  )
  return <input {...props} disabled={disabled} className={controlClassName} />
}

/**
 * React component: Select Input.
 */
export function SelectInput({ className = '', children, ...props }) {
  const controlClassName = useControlClassName(className)
  return (
    <select {...props} className={controlClassName}>
      {children}
    </select>
  )
}

/**
 * Catalog-only searchable select (type-to-filter; value must come from options).
 * Orphan values stay visible so existing rows can load without a catalog match.
 */
export function SearchableSelect({
  value = '',
  options = [],
  onChange,
  onQueryChange = null,
  placeholder = 'Search…',
  disabled = false,
  className = '',
  emptyMessage = 'No matches',
  maxVisible = 100,
  clearLabel = 'Clear',
}) {
  const listId = useId()
  const rootRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [highlight, setHighlight] = useState(0)

  const normalizedOptions = useMemo(
    () =>
      (options || [])
        .map((option) => {
          if (option == null) return null
          if (typeof option === 'string') {
            return { value: option, label: option }
          }
          const optionValue = option.value ?? option.label ?? ''
          if (!optionValue && optionValue !== 0) return null
          return {
            ...option,
            value: String(optionValue),
            label: String(option.label ?? optionValue),
          }
        })
        .filter(Boolean),
    [options],
  )

  const selected = useMemo(
    () => normalizedOptions.find((option) => option.value === value) || null,
    [normalizedOptions, value],
  )

  const orphanOption = useMemo(
    () =>
      value && !selected
        ? { value, label: `${value} (current)`, orphan: true }
        : null,
    [selected, value],
  )

  const filterText = open ? query : ''
  const filtered = useMemo(() => {
    const pool = orphanOption ? [orphanOption, ...normalizedOptions] : normalizedOptions
    const needle = filterText.trim().toLowerCase()
    if (!needle) {
      return pool.slice(0, maxVisible)
    }
    const matches = pool.filter((option) => {
      const haystack = `${option.label} ${option.value} ${option.country || ''} ${option.country_abbreviation || ''}`.toLowerCase()
      return haystack.includes(needle)
    })
    return matches.slice(0, maxVisible)
  }, [filterText, maxVisible, normalizedOptions, orphanOption])

  useEffect(() => {
    if (!open) {
      return undefined
    }
    function handlePointer(event) {
      if (rootRef.current && !rootRef.current.contains(event.target)) {
        setOpen(false)
        setQuery('')
      }
    }
    document.addEventListener('mousedown', handlePointer)
    return () => document.removeEventListener('mousedown', handlePointer)
  }, [open])

  const highlightResetKey = `${filterText}|${open}`
  const [seenHighlightKey, setSeenHighlightKey] = useState(highlightResetKey)
  if (seenHighlightKey !== highlightResetKey) {
    setSeenHighlightKey(highlightResetKey)
    setHighlight(0)
  }

  function emitQuery(next) {
    setQuery(next)
    onQueryChange?.(next)
  }

  function selectOption(option) {
    onChange?.(option.value, option)
    setOpen(false)
    setQuery('')
    onQueryChange?.('')
  }

  function clearValue() {
    onChange?.('', null)
    setOpen(false)
    setQuery('')
    onQueryChange?.('')
  }

  function handleKeyDown(event) {
    if (disabled) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      if (!open) {
        setOpen(true)
        return
      }
      setHighlight((current) => Math.min(current + 1, Math.max(filtered.length - 1, 0)))
      return
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault()
      setHighlight((current) => Math.max(current - 1, 0))
      return
    }
    if (event.key === 'Enter' && open) {
      event.preventDefault()
      const option = filtered[highlight]
      if (option && !option.orphan) {
        selectOption(option)
      } else if (option?.orphan) {
        setOpen(false)
        setQuery('')
      }
      return
    }
    if (event.key === 'Escape') {
      setOpen(false)
      setQuery('')
      onQueryChange?.('')
    }
  }

  const displayValue = open ? query : selected?.label || orphanOption?.label || ''
  const controlClassName = useControlClassName(
    joinClasses('pr-16', disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer'),
  )

  return (
    <div ref={rootRef} className={joinClasses('relative', className)}>
      <input
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        disabled={disabled}
        placeholder={placeholder}
        value={displayValue}
        onChange={(event) => {
          if (!open) setOpen(true)
          emitQuery(event.target.value)
        }}
        onFocus={() => {
          if (!disabled) {
            setOpen(true)
            setQuery('')
          }
        }}
        onKeyDown={handleKeyDown}
        className={controlClassName}
      />
      <div className="pointer-events-none absolute inset-y-0 right-2 flex items-center gap-1">
        {value && !disabled ? (
          <button
            type="button"
            tabIndex={-1}
            onClick={clearValue}
            className="pointer-events-auto rounded-md px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-faint transition hover:bg-paper-deep hover:text-ink"
          >
            {clearLabel}
          </button>
        ) : null}
        <span
          aria-hidden="true"
          className={joinClasses(
            'inline-flex h-6 w-6 items-center justify-center rounded-md border border-rule bg-paper-deep text-ink-faint',
            open ? 'border-link text-link' : '',
          )}
        >
          <svg viewBox="0 0 12 12" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="1.75">
            <path d="M2.5 4.5 L6 8 L9.5 4.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
      </div>
      {open && !disabled ? (
        <div
          id={listId}
          role="listbox"
          className="absolute left-0 right-0 z-40 mt-2 max-h-64 overflow-y-auto border border-rule bg-paper-raised p-1.5 shadow-lg"
        >
          {filtered.length === 0 ? (
            <p className="px-2 py-2 text-xs text-ink-faint">{emptyMessage}</p>
          ) : (
            filtered.map((option, index) => (
              <button
                key={`${option.value}-${option.country || ''}-${option.orphan ? 'orphan' : 'opt'}`}
                type="button"
                role="option"
                aria-selected={option.value === value}
                disabled={Boolean(option.orphan)}
                onMouseEnter={() => setHighlight(index)}
                onClick={() => {
                  if (!option.orphan) selectOption(option)
                }}
                className={joinClasses(
                  'flex w-full items-center rounded-lg px-2.5 py-2 text-left text-sm transition',
                  option.orphan
                    ? 'cursor-default text-ink-faint'
                    : index === highlight
                      ? 'bg-paper-deep text-ink'
                      : 'text-ink hover:bg-paper-deep',
                )}
              >
                {option.label}
              </button>
            ))
          )}
        </div>
      ) : null}
    </div>
  )
}

/**
 * React component: Text Area Input.
 */
export function TextAreaInput({ className = '', rows = 4, ...props }) {
  const controlClassName = useControlClassName(joinClasses('resize-y', className))
  return <textarea {...props} rows={rows} className={controlClassName} />
}

/**
 * React component: Toggle Field.
 */
export function ToggleField({ label, hint = null, tip = null, checked, onChange, disabled = false }) {
  const compact = useAuthoringDensity() === 'compact'
  return (
    <div
      className={joinClasses(
        'flex w-full items-center justify-between gap-3 border text-left transition',
        compact ? 'px-2.5 py-1.5' : 'px-4 py-3',
        checked
          ? 'border-link/40 bg-paper-deep text-ink'
          : 'border-rule bg-paper-raised text-ink',
        disabled ? 'opacity-60' : '',
      )}
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <p className="text-sm font-semibold">{label}</p>
          {tip ? <HelpTip content={tip} label={`About ${label}`} /> : null}
        </div>
        {hint ? <p className="mt-1 text-xs text-ink-faint">{hint}</p> : null}
      </div>
      <button
        type="button"
        disabled={disabled}
        aria-pressed={checked}
        aria-label={`${label}: ${checked ? 'On' : 'Off'}`}
        onClick={() => {
          if (!disabled) onChange(!checked)
        }}
        className={joinClasses(
          'inline-flex min-w-16 shrink-0 justify-center border px-2.5 py-1 text-[11px] font-semibold uppercase tracking-[0.18em] transition disabled:cursor-not-allowed',
          checked
            ? 'border-link/40 bg-paper-deep text-link hover:brightness-110'
            : 'border-rule bg-paper-deep text-ink-faint hover:border-rule-strong',
        )}
      >
        {checked ? 'On' : 'Off'}
      </button>
    </div>
  )
}

/**
 * React component: Action Button.
 */
export function ActionButton({ tone = 'default', size = 'md', className = '', ...props }) {
  const chromeTone =
    tone === 'accent' || tone === 'save'
      ? 'save'
      : tone === 'danger' || tone === 'delete'
        ? 'delete'
        : tone === 'create' || tone === 'clone' || tone === 'restart' || tone === 'view'
          ? tone
          : 'default'

  return <button {...props} className={authoringChromeClass(chromeTone, className, size)} />
}

/**
 * React component: Authoring Page Grid.
 */
export function AuthoringPageGrid({ children, className = '' }) {
  const devTools = isDevToolsEnabled()
  const items = Children.toArray(children)
  const visible = devTools ? items : items.slice(0, 1)
  const split = devTools && visible.length > 1
  return (
    <div
      data-authoring-columns={split ? '2' : '1'}
      className={joinClasses(
        'grid gap-4',
        split ? '2xl:grid-cols-[minmax(0,2.5fr)_minmax(20rem,1fr)]' : '',
        className,
      )}
    >
      {visible}
    </div>
  )
}

/**
 * React component: Section Navigator.
 */
export function SectionNavigator({ sections }) {
  function jumpTo(sectionId) {
    globalThis.document?.getElementById(sectionId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <div className="border border-rule bg-paper-raised p-4">
      <p className="text-xs font-semibold uppercase tracking-[0.3em] text-ink-faint">Build Flow</p>
      <div className="mt-3 flex flex-wrap gap-2">
        {sections.map((section, index) => (
          <button
            key={section.id}
            type="button"
            onClick={() => jumpTo(section.id)}
            className="border border-rule bg-paper px-3 py-2 text-xs font-semibold uppercase tracking-[0.18em] text-ink transition hover:border-link hover:text-link"
          >
            {index + 1}. {section.label}
          </button>
        ))}
      </div>
    </div>
  )
}

/**
 * Sticky right-rail guide for two-column authoring: section jumps + readiness checks.
 * Shown as AuthoringPageGrid's second child when dev tools enable the split layout.
 */
export function AuthoringGuideRail({
  title = 'Guide',
  subtitle = 'Jump sections and check readiness while you edit.',
  sections = [],
  checks = [],
  children = null,
}) {
  function jumpTo(sectionId) {
    globalThis.document?.getElementById(sectionId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const readyCount = checks.filter((check) => check.ok).length

  return (
    <aside className="min-w-0 space-y-4 2xl:sticky 2xl:top-4 2xl:self-start">
      <section className="border border-rule bg-paper-raised p-5">
        <div className="mb-4 border-b border-rule pb-4">
          <h2 className="text-lg font-semibold text-ink">{title}</h2>
          {subtitle ? <p className="mt-1 text-sm text-ink-faint">{subtitle}</p> : null}
        </div>

        {sections.length ? (
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">Sections</p>
            <div className="mt-3 flex flex-col gap-1.5">
              {sections.map((section, index) => (
                <button
                  key={section.id}
                  type="button"
                  onClick={() => jumpTo(section.id)}
                  className="border border-rule bg-paper px-3 py-2 text-left text-xs font-semibold uppercase tracking-[0.14em] text-ink transition hover:border-link hover:text-link"
                >
                  {index + 1}. {section.label}
                </button>
              ))}
            </div>
          </div>
        ) : null}

        {checks.length ? (
          <div className={sections.length ? 'mt-5 border-t border-rule pt-4' : ''}>
            <div className="flex items-baseline justify-between gap-2">
              <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">Readiness</p>
              <p className="text-xs text-ink-muted">
                {readyCount}/{checks.length}
              </p>
            </div>
            <ul className="mt-3 space-y-2">
              {checks.map((check) => (
                <li key={check.label} className="flex items-start gap-2 text-sm">
                  <span
                    className={
                      check.ok
                        ? 'mt-0.5 inline-block h-2 w-2 shrink-0 rounded-full bg-success'
                        : 'mt-0.5 inline-block h-2 w-2 shrink-0 rounded-full bg-ink-faint'
                    }
                    aria-hidden="true"
                  />
                  <span className={check.ok ? 'text-ink' : 'text-ink-muted'}>
                    {check.label}
                    {check.detail ? <span className="mt-0.5 block text-xs text-ink-faint">{check.detail}</span> : null}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {children ? (
          <div className={sections.length || checks.length ? 'mt-5 border-t border-rule pt-4 text-sm text-ink-muted' : 'text-sm text-ink-muted'}>
            {children}
          </div>
        ) : null}
      </section>
    </aside>
  )
}

/**
 * React component: Stat Pill Grid.
 */
export function StatPillGrid({ children, className = '' }) {
  return (
    <div
      className={joinClasses(
        'grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(100%,11.5rem),1fr))]',
        className,
      )}
    >
      {children}
    </div>
  )
}

/**
 * React component: Stat Pill.
 */
export function StatPill({ label, value, tone = 'default' }) {
  const toneClass =
    tone === 'accent'
      ? 'border-link/30 bg-paper-deep text-link'
      : tone === 'success'
        ? 'border-success/30 bg-success-soft text-success'
        : 'border-rule bg-paper-deep text-ink'

  return (
    <div className={joinClasses('min-w-0 border px-4 py-3.5', toneClass)}>
      <p className="text-[11px] font-semibold uppercase leading-snug tracking-[0.18em] text-ink-faint break-words">
        {label}
      </p>
      <p className="mt-1.5 text-base font-semibold leading-snug text-ink break-words">{value}</p>
    </div>
  )
}

const authoringDialogEscapeStack = []

/**
 * React component: Authoring Dialog.
 */
export function AuthoringDialog({
  open,
  title,
  message,
  children = null,
  wide = false,
  onClose = null,
  stacked = false,
}) {
  const titleId = useId()

  useEffect(() => {
    if (!open || !onClose) {
      return undefined
    }
    const entry = { onClose }
    authoringDialogEscapeStack.push(entry)
    function onKey(event) {
      if (event.key !== 'Escape') {
        return
      }
      const top = authoringDialogEscapeStack[authoringDialogEscapeStack.length - 1]
      if (top !== entry) {
        return
      }
      event.preventDefault()
      event.stopImmediatePropagation()
      onClose()
    }
    document.addEventListener('keydown', onKey, true)
    return () => {
      const index = authoringDialogEscapeStack.indexOf(entry)
      if (index >= 0) {
        authoringDialogEscapeStack.splice(index, 1)
      }
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open, onClose])

  if (!open) {
    return null
  }

  return (
    <div
      className={joinClasses(
        'fixed inset-0 flex items-center justify-center p-4',
        stacked ? 'z-[70]' : 'z-50',
      )}
    >
      {onClose ? (
        <button type="button" className="absolute inset-0 bg-ink/50" aria-label="Close dialog" onClick={onClose} />
      ) : (
        <div className="absolute inset-0 bg-ink/50" aria-hidden="true" />
      )}
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className={joinClasses(
          'relative max-h-[90vh] w-full overflow-y-auto border border-rule bg-paper-raised p-6 shadow-xl',
          wide ? 'max-w-2xl' : 'max-w-md',
        )}
      >
        <p id={titleId} className="text-lg font-semibold text-ink">
          {title}
        </p>
        {message ? <p className="mt-2 text-sm leading-6 text-ink-muted">{message}</p> : null}
        {children ? <div className="mt-5">{children}</div> : null}
      </div>
    </div>
  )
}

/**
 * In-app confirm. Cancel, Escape, and backdrop abort. Confirm proceeds.
 */
export function ConfirmDialog({
  open,
  title = 'Confirm',
  message,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  tone = 'accent',
  onCancel,
  onConfirm,
}) {
  return (
    <AuthoringDialog open={open} title={title} message={message} onClose={onCancel} stacked>
      <div className="flex flex-wrap justify-end gap-3">
        <ActionButton type="button" onClick={onCancel}>
          {cancelLabel}
        </ActionButton>
        <ActionButton type="button" tone={tone} onClick={onConfirm}>
          {confirmLabel}
        </ActionButton>
      </div>
    </AuthoringDialog>
  )
}

/**
 * In-app prompt with a text field. Cancel, Escape, and backdrop abort.
 */
export function PromptDialog({
  open,
  title = 'Rename',
  message,
  label = 'Name',
  defaultValue = '',
  confirmLabel = 'OK',
  cancelLabel = 'Cancel',
  onCancel,
  onConfirm,
}) {
  const [value, setValue] = useState(defaultValue)

  useEffect(() => {
    if (open) {
      setValue(defaultValue)
    }
  }, [open, defaultValue])

  function submit() {
    onConfirm?.(value)
  }

  return (
    <AuthoringDialog open={open} title={title} message={message} onClose={onCancel} stacked>
      <div className="space-y-4">
        <Field label={label}>
          <TextInput
            value={value}
            autoFocus
            onChange={(event) => setValue(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                submit()
              }
            }}
          />
        </Field>
        <div className="flex flex-wrap justify-end gap-3">
          <ActionButton type="button" onClick={onCancel}>
            {cancelLabel}
          </ActionButton>
          <ActionButton type="button" tone="accent" onClick={submit}>
            {confirmLabel}
          </ActionButton>
        </div>
      </div>
    </AuthoringDialog>
  )
}

/**
 * Promise-based confirm helper. Cancel resolves false; Confirm resolves true.
 */
export function useConfirmDialog() {
  const pendingRef = useRef(null)
  const [pending, setPending] = useState(null)

  function requestConfirm(options = {}) {
    return new Promise((resolve) => {
      const previous = pendingRef.current
      if (previous) {
        previous.resolve(false)
      }
      const next = { ...options, resolve }
      pendingRef.current = next
      setPending(next)
    })
  }

  function settle(ok) {
    const current = pendingRef.current
    pendingRef.current = null
    setPending(null)
    current?.resolve(Boolean(ok))
  }

  const confirmDialog = (
    <ConfirmDialog
      open={Boolean(pending)}
      title={pending?.title || 'Confirm'}
      message={pending?.message || ''}
      confirmLabel={pending?.confirmLabel}
      cancelLabel={pending?.cancelLabel}
      tone={pending?.tone}
      onCancel={() => settle(false)}
      onConfirm={() => settle(true)}
    />
  )

  return { requestConfirm, confirmDialog }
}

/**
 * Promise-based prompt helper. Cancel resolves null; Confirm resolves the typed string.
 */
export function usePromptDialog() {
  const pendingRef = useRef(null)
  const [pending, setPending] = useState(null)

  function requestPrompt(options = {}) {
    return new Promise((resolve) => {
      const previous = pendingRef.current
      if (previous) {
        previous.resolve(null)
      }
      const next = { ...options, resolve }
      pendingRef.current = next
      setPending(next)
    })
  }

  function settle(value) {
    const current = pendingRef.current
    pendingRef.current = null
    setPending(null)
    current?.resolve(value)
  }

  const promptDialog = (
    <PromptDialog
      open={Boolean(pending)}
      title={pending?.title || 'Rename'}
      message={pending?.message || ''}
      label={pending?.label || 'Name'}
      defaultValue={pending?.defaultValue || ''}
      confirmLabel={pending?.confirmLabel}
      cancelLabel={pending?.cancelLabel}
      onCancel={() => settle(null)}
      onConfirm={(value) => settle(value)}
    />
  )

  return { requestPrompt, promptDialog }
}

/**
 * React component: Status Banner.
 */
export function StatusBanner({ tone = 'info', title, message, children = null }) {
  const toneClass =
    tone === 'success'
      ? 'border-success/30 bg-success-soft text-success'
      : tone === 'error'
        ? 'border-danger/30 bg-danger-soft text-danger'
        : tone === 'warning'
          ? 'border-warning/30 bg-warning-soft text-warning'
          : 'border-link/30 bg-paper-deep text-link'

  return (
    <div className={joinClasses('border p-4', toneClass)}>
      <p className="text-sm font-semibold">{title}</p>
      <p className="mt-1 text-sm text-ink">{message}</p>
      {children ? <div className="mt-3">{children}</div> : null}
    </div>
  )
}

/**
 * React component: Json Preview.
 * Collapsible like other advanced authoring panels; default hidden so Expand All
 * does not dump a huge JSON block into the page.
 */
export function JsonPreview({ title = 'Payload Preview', subtitle, payload, debounceMs = 350 }) {
  const compact = useAuthoringDensity() === 'compact'
  const [expanded, setExpanded] = useCollapsibleExpanded(false, { followExpandAll: false })
  const contentId = useId()
  const debouncedPayload = useDebouncedValue(payload, debounceMs)
  const previewText = useMemo(() => {
    try {
      return JSON.stringify(debouncedPayload, null, 2)
    } catch {
      return 'Preview unavailable — payload could not be serialized.'
    }
  }, [debouncedPayload])

  if (!isDevToolsEnabled()) {
    return null
  }

  return (
    <section
      data-expanded={expanded ? 'true' : 'false'}
      data-follow-expand-all="false"
      className={joinClasses('border border-rule bg-paper-raised', compact ? 'p-3' : 'p-5')}
    >
      <div
        className={joinClasses(
          'flex flex-col gap-3 border-b border-rule sm:flex-row sm:items-end sm:justify-between',
          compact ? 'mb-2 pb-2' : 'mb-4 pb-4',
        )}
      >
        <div>
          <h2 className="font-display text-xl font-bold text-ink">{title}</h2>
          {subtitle ? <p className="mt-1 text-sm text-ink-muted">{subtitle}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
          <CollapseToggle
            expanded={expanded}
            onToggle={() => setExpanded((value) => !value)}
            ariaControls={contentId}
          />
        </div>
      </div>
      {expanded ? (
        <div id={contentId}>
          <pre className="overflow-x-auto border border-rule bg-paper-deep p-4 text-xs leading-6 text-ink">
            {previewText}
          </pre>
        </div>
      ) : null}
    </section>
  )
}

/**
 * React component: Authoring Error Boundary.
 */
export class AuthoringErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <StatusBanner
          tone="error"
          title="Authoring form crashed"
          message={this.state.error.message || 'An unexpected rendering error occurred while editing this form.'}
        >
          <ActionButton type="button" onClick={() => globalThis.location.reload()}>
            Reload page
          </ActionButton>
        </StatusBanner>
      )
    }

    return this.props.children
  }
}

/**
 * React component: Requirement Badge.
 */
export function RequirementBadge({ required = false }) {
  return (
    <span
      className={joinClasses(
        'inline-flex px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em]',
        required ? 'bg-warning-soft text-warning' : 'bg-paper-deep text-ink-faint',
      )}
    >
      {required ? 'Required' : 'Optional'}
    </span>
  )
}

/**
 * React component: Help Panel.
 */
export function HelpPanel({ title, summary = null, children, className = '', triggerClassName = null }) {
  const [open, setOpen] = useState(false)

  return (
    <>
      <button
        type="button"
        data-testid="authoring-help"
        aria-label={`Help: ${title}`}
        title={title}
        onClick={() => setOpen(true)}
        className={
          triggerClassName
            || joinClasses(
              'inline-flex h-7 w-7 shrink-0 items-center justify-center border border-rule bg-paper-raised text-sm font-semibold text-ink-faint transition hover:border-link hover:text-link',
              className,
            )
        }
      >
        ?
      </button>
      <AuthoringDialog open={open} title={title} message={summary} wide onClose={() => setOpen(false)}>
        <div className="space-y-3">{children}</div>
        <div className="mt-5 flex justify-end">
          <ActionButton type="button" onClick={() => setOpen(false)}>
            Close
          </ActionButton>
        </div>
      </AuthoringDialog>
    </>
  )
}

/**
 * React component: Help Text.
 */
export function HelpText({ children, className = '' }) {
  return <p className={joinClasses('text-sm leading-6 text-ink-muted', className)}>{children}</p>
}

/**
 * React component: Help List.
 */
export function HelpList({ items = [] }) {
  return (
    <ul className="space-y-2 text-sm leading-6 text-ink-muted">
      {items.map((item) => (
        <li key={item} className="flex gap-2">
          <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-link" />
          <span>{item}</span>
        </li>
      ))}
    </ul>
  )
}

/**
 * React component: Help Field Guide.
 */
export function HelpFieldGuide({ fields = [] }) {
  return (
    <div className="space-y-2">
      {fields.map((field) => (
        <div key={field.label} className="border border-rule bg-paper px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-[0.18em] text-ink">{field.label}</span>
            <RequirementBadge required={field.required} />
          </div>
          <p className="mt-1 text-xs leading-5 text-ink-faint">{field.description}</p>
          {field.example ? <p className="mt-1 text-xs text-ink-faint">Example: {field.example}</p> : null}
        </div>
      ))}
    </div>
  )
}

/**
 * React component: Example Block.
 */
export function ExampleBlock({ title = 'Example', children }) {
  return (
    <div>
      <p className="text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-faint">{title}</p>
      <pre className="mt-2 overflow-x-auto border border-rule bg-paper-deep p-3 text-xs leading-5 text-ink">
        {children}
      </pre>
    </div>
  )
}

/**
 * React component: Help Callout.
 */
export function HelpCallout({ title, children, tone = 'info' }) {
  const toneClass =
    tone === 'warning'
      ? 'border-warning/30 bg-warning-soft text-warning'
      : tone === 'success'
        ? 'border-success/30 bg-success-soft text-success'
        : 'border-link/40 bg-paper-deep text-ink'

  return (
    <div className={joinClasses('border px-3 py-2.5 text-sm leading-6', toneClass)}>
      {title ? <p className="font-semibold">{title}</p> : null}
      <div className={title ? 'mt-1 text-ink' : ''}>{children}</div>
    </div>
  )
}
