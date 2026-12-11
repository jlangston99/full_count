/*
 * FILE GUIDE — Sidebar.jsx
 * What this is: Hardcoded left navigation (SIM-316). Not an editor.
 * What the user sees: HOME, CLUB, INTERNATIONAL, PLAYERS, HISTORY, SETTINGS, and File.
 * API endpoints: None here. Big XII visibility uses tournaments already loaded by the shell,
 *   plus world status when a later ladder flag is present.
 */
import { Link, useLocation } from 'react-router-dom'

import { collapseToggleClass } from './CollapsibleSection.jsx'
import LogoBadge from './LogoBadge.jsx'
import { useJson } from '../lib/api.js'
import { APP_DISPLAY_NAME, APP_MARK_PATH } from '../lib/branding.js'
import { EDIT_LEAGUE_TABS, navItemIsActive, sidebarGroups } from '../lib/sidebarNav.js'

export { navItemIsActive } from '../lib/sidebarNav.js'

function saveNameAbbreviation(name) {
  const parts = String(name || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
  if (parts.length >= 2) {
    return parts
      .slice(0, 3)
      .map((part) => part[0].toUpperCase())
      .join('')
  }
  return (parts[0] || 'SAVE').slice(0, 3).toUpperCase()
}

const fileButtonClass =
  'border border-rule bg-paper-raised px-3 py-2 text-center text-xs font-semibold uppercase tracking-[0.16em] text-ink transition hover:border-rule-strong hover:bg-paper-deep'

function LinkItem({ item, onNavigate }) {
  const location = useLocation()
  const isActive = navItemIsActive(item.to, location)
  return (
    <Link
      to={item.to}
      onClick={onNavigate}
      aria-current={isActive ? 'page' : undefined}
      className={[
        'flex items-center border-l-2 px-3 py-2 text-sm font-medium transition',
        isActive
          ? 'border-accent bg-paper-deep text-ink'
          : 'border-transparent text-ink-muted hover:border-rule-strong hover:bg-paper-deep/70 hover:text-ink',
      ].join(' ')}
    >
      <span className="min-w-0 leading-5">{item.label}</span>
    </Link>
  )
}

function EditLeagueTabs({ onNavigate }) {
  const location = useLocation()
  return (
    <div className="space-y-1">
      <p className="px-3 pt-1 text-sm font-medium text-ink">Edit League</p>
      <div className="grid grid-cols-2 gap-1 px-2" role="tablist" aria-label="Edit League">
        {EDIT_LEAGUE_TABS.map((tab) => {
          const active = navItemIsActive(tab.to, location)
          return (
            <Link
              key={tab.to}
              to={tab.to}
              role="tab"
              aria-selected={active}
              title={tab.title || undefined}
              onClick={onNavigate}
              className={[
                'border px-2 py-1.5 text-center text-xs font-semibold uppercase tracking-[0.12em] transition',
                active
                  ? 'border-accent bg-paper-deep text-ink'
                  : 'border-rule text-ink-muted hover:border-rule-strong hover:text-ink',
              ].join(' ')}
            >
              {tab.label}
            </Link>
          )
        })}
      </div>
    </div>
  )
}

function Sidebar({
  open,
  collapsed = false,
  onClose,
  onToggleCollapse,
  saveName = 'Worldwide Federation',
  saveBusy = false,
  onSaveWorld,
  onLoadWorld,
  onSaveAsTemplate,
  onImportWorld,
  tournaments = null,
  tournamentsLoaded = false,
}) {
  const closeIfMobile = onClose || (() => {})
  const saveLabel = saveName || 'Worldwide Federation'
  const saveAbbr = saveNameAbbreviation(saveLabel)
  const world = useJson('/api/world/status')
  const groups = sidebarGroups({
    tournaments,
    tournamentsLoaded,
    worldActive: world.data?.active || null,
  })

  return (
    <>
      {open ? (
        <button
          type="button"
          aria-label="Close navigation"
          className="fixed inset-0 z-30 bg-ink/40 xl:hidden"
          onClick={onClose}
        />
      ) : null}
      <aside
        className={[
          // Mobile: off-canvas fixed drawer. Desktop expanded: fixed pin (SIM-400) —
          // grid column in App.jsx reserves the 280px gutter while aside stays in viewport.
          'flex h-full flex-col border-r border-rule bg-paper-raised px-4 py-5',
          'fixed inset-y-0 left-0 z-40 w-[280px] transition-transform duration-200 xl:z-auto',
          open ? 'translate-x-0' : '-translate-x-full',
          collapsed
            ? 'xl:-translate-x-full'
            : 'xl:translate-x-0 xl:h-screen xl:max-h-dvh',
        ].join(' ')}
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-rule pb-5">
          <LogoBadge
            size="sm"
            shape="rounded-sm"
            logoPath={APP_MARK_PATH}
            entity={{
              abbreviation: saveAbbr,
              color_primary: '#1c1917',
              color_secondary: '#1e3a5f',
            }}
            label={saveLabel}
          />
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">{APP_DISPLAY_NAME}</p>
            <h1 className="mt-1 font-display text-lg font-bold text-ink" title="Save file name">
              <span className="block truncate">{saveLabel}</span>
            </h1>
          </div>
          {onToggleCollapse ? (
            <button
              type="button"
              onClick={onToggleCollapse}
              aria-expanded={!collapsed}
              aria-label={collapsed ? 'Show navigation' : 'Hide navigation'}
              className={`${collapseToggleClass} hidden xl:inline-flex`}
            >
              {collapsed ? 'Show ▸' : 'Hide ◂'}
            </button>
          ) : null}
        </div>

        <div className="mt-6 min-h-0 flex-1 space-y-6 overflow-y-auto">
          {groups.map((group) => (
            <div key={group.title} className="space-y-3">
              <p className="px-2 text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">{group.title}</p>
              <nav className="space-y-0.5" aria-label={group.title}>
                {group.items.map((item) =>
                  item.kind === 'edit-league' ? (
                    <EditLeagueTabs key="edit-league" onNavigate={closeIfMobile} />
                  ) : (
                    <LinkItem key={item.to} item={item} onNavigate={closeIfMobile} />
                  ),
                )}
              </nav>
            </div>
          ))}
        </div>

        <div className="shrink-0 space-y-3 border-t border-rule pt-4">
          <div className="space-y-3">
            <p className="px-2 text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">File</p>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                disabled={saveBusy}
                onClick={() => {
                  onSaveWorld?.()
                  closeIfMobile()
                }}
                className={[
                  fileButtonClass,
                  saveBusy ? 'cursor-not-allowed opacity-50' : '',
                ].join(' ')}
              >
                {saveBusy ? 'Saving…' : 'Save'}
              </button>
              <button
                type="button"
                onClick={() => {
                  onLoadWorld?.()
                  closeIfMobile()
                }}
                className={fileButtonClass}
              >
                Load
              </button>
              <button
                type="button"
                onClick={() => {
                  onSaveAsTemplate?.()
                  closeIfMobile()
                }}
                className={fileButtonClass}
              >
                Template
              </button>
              <button
                type="button"
                onClick={() => {
                  onImportWorld?.()
                  closeIfMobile()
                }}
                className={fileButtonClass}
              >
                Import
              </button>
            </div>
          </div>
        </div>
      </aside>
    </>
  )
}

export default Sidebar
