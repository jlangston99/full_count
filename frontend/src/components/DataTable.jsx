/*
 * FILE GUIDE — DataTable.jsx
 * What this is: Sortable, filterable data table for list pages.
 * What the user sees: Search box, sortable headers, and row rendering.
 * API endpoints: None
 */
// --- Section: Imports ---
import { useMemo, useRef, useState } from 'react'

import { HelpTip } from './AuthoringKit.jsx'

const ROW_HEIGHT_PX = 46
const VIRTUALIZE_THRESHOLD = 120
const VIRTUAL_OVERSCAN = 8

/**
 * Read the value used for sorting/filtering a column — custom accessor or row key.
 */
function readCellValue(row, column) {
  if (typeof column.sortAccessor === 'function') {
    return column.sortAccessor(row)
  }
  if (column.key in row) {
    return row[column.key]
  }
  return null
}

/**
 * Compare two cell values for sort order; blanks sort last.
 */
function compareValues(left, right) {
  if (left === right) {
    return 0
  }
  if (left === null || left === undefined || left === '') {
    return 1
  }
  if (right === null || right === undefined || right === '') {
    return -1
  }

  if (typeof left === 'number' && typeof right === 'number') {
    return left - right
  }

  return String(left).localeCompare(String(right), undefined, { numeric: true, sensitivity: 'base' })
}

/**
 * True if any column value contains the filter text (case-insensitive).
 */
function rowMatchesFilter(row, filterText, columns) {
  if (!filterText) {
    return true
  }

  const needle = filterText.trim().toLowerCase()
  if (!needle) {
    return true
  }

  return columns.some((column) => {
    const value = readCellValue(row, column)
    if (value === null || value === undefined) {
      return false
    }
    return String(value).toLowerCase().includes(needle)
  })
}

/**
 * React component: Data Table.
 */
function DataTable({
  columns,
  rows,
  getRowKey = (row, index) => row?.id ?? index,
  emptyText = 'No rows to display.',
  className = '',
  sortable = false,
  filterable = false,
  filterPlaceholder = 'Filter rows...',
  defaultSort = null,
  onRowClick = null,
  rowClassName = '',
  tableClassName = '',
  getRowStyle = null,
  maxVisibleRows = null,
}) {
  const [sortState, setSortState] = useState(defaultSort)
  const [filterText, setFilterText] = useState('')
  // Paginated API payloads ({ items, total }) must be unwrapped by callers;
  // coerce here so a missed unwrap fails soft instead of "X is not iterable".
  const rowList = Array.isArray(rows) ? rows : Array.isArray(rows?.items) ? rows.items : []

  const filteredRows = useMemo(() => {
    if (!filterable || !filterText.trim()) {
      return rowList
    }
    return rowList.filter((row) => rowMatchesFilter(row, filterText, columns))
  }, [columns, filterText, filterable, rowList])

  const sortedRows = useMemo(() => {
    if (!sortable || !sortState?.key) {
      return filteredRows
    }

    const sortColumn = columns.find((column) => column.key === sortState.key)
    if (!sortColumn) {
      return filteredRows
    }

    const direction = sortState.direction === 'desc' ? -1 : 1
    return [...filteredRows].sort((leftRow, rightRow) => {
      const leftValue = readCellValue(leftRow, sortColumn)
      const rightValue = readCellValue(rightRow, sortColumn)
      return compareValues(leftValue, rightValue) * direction
    })
  }, [columns, filteredRows, sortable, sortState])

  const shouldScrollBody = maxVisibleRows != null && sortedRows.length > maxVisibleRows
  const shouldVirtualize = sortedRows.length > VIRTUALIZE_THRESHOLD
  const scrollRef = useRef(null)
  const [scrollTop, setScrollTop] = useState(0)
  const viewportRows = maxVisibleRows || 16
  const viewportHeight = viewportRows * ROW_HEIGHT_PX

  const virtualWindow = useMemo(() => {
    if (!shouldVirtualize) {
      return { start: 0, end: sortedRows.length, offsetY: 0, totalHeight: 0 }
    }
    const start = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT_PX) - VIRTUAL_OVERSCAN)
    const visibleCount = Math.ceil(viewportHeight / ROW_HEIGHT_PX) + VIRTUAL_OVERSCAN * 2
    const end = Math.min(sortedRows.length, start + visibleCount)
    return {
      start,
      end,
      offsetY: start * ROW_HEIGHT_PX,
      totalHeight: sortedRows.length * ROW_HEIGHT_PX,
    }
  }, [shouldVirtualize, scrollTop, sortedRows.length, viewportHeight])

  const renderedRows = shouldVirtualize
    ? sortedRows.slice(virtualWindow.start, virtualWindow.end)
    : sortedRows

  function toggleSort(column) {
    if (!sortable || column.sortable === false) {
      return
    }

    setSortState((current) => {
      if (!current || current.key !== column.key) {
        return { key: column.key, direction: 'asc' }
      }
      if (current.direction === 'asc') {
        return { key: column.key, direction: 'desc' }
      }
      return null
    })
  }

  if (!rows?.length) {
    return (
      <div className="border border-dashed border-rule-strong bg-paper-deep/40 px-4 py-8 text-center text-sm text-ink-muted">
        {emptyText}
      </div>
    )
  }

  return (
    <div className={`w-full space-y-3 ${className}`}>
      {filterable ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input
            type="search"
            value={filterText}
            onChange={(event) => setFilterText(event.target.value)}
            placeholder={filterPlaceholder}
            className="w-full max-w-sm border border-rule bg-paper-raised px-2 py-1.5 text-sm text-ink outline-none transition placeholder:text-ink-faint focus:border-link"
          />
          <p className="text-xs uppercase tracking-[0.18em] text-ink-faint">
            {sortedRows.length} of {rows.length} rows
          </p>
        </div>
      ) : null}

      {!sortedRows.length ? (
        <div className="border border-dashed border-rule-strong bg-paper-deep/40 px-4 py-8 text-center text-sm text-ink-muted">
          No rows match the current filter.
        </div>
      ) : (
        <div
          ref={scrollRef}
          className={`w-full overflow-x-auto border border-rule ${
            shouldScrollBody || shouldVirtualize ? 'overflow-y-auto' : ''
          }`}
          style={
            shouldVirtualize
              ? { maxHeight: `${viewportHeight}px` }
              : shouldScrollBody
                ? { maxHeight: `${maxVisibleRows * 2.85}rem` }
                : undefined
          }
          onScroll={
            shouldVirtualize
              ? (event) => setScrollTop(event.currentTarget.scrollTop)
              : undefined
          }
        >
          <table className={`w-full min-w-full divide-y divide-rule text-left ${tableClassName}`}>
            <thead className={`bg-paper-deep ${shouldScrollBody || shouldVirtualize ? 'sticky top-0 z-10' : ''}`}>
              <tr>
                {columns.map((column) => {
                  const headerLabel =
                    typeof column.header === 'string' && column.header ? column.header : column.key
                  return (
                    <th
                      key={column.key}
                      title={column.title || undefined}
                      className={`px-3 py-2.5 text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint ${column.headerClassName || ''}`}
                    >
                      <span className="inline-flex items-center gap-1">
                        {sortable && column.sortable !== false ? (
                          <button
                            type="button"
                            title={column.title || undefined}
                            onClick={() => toggleSort(column)}
                            className="inline-flex items-center gap-1 text-left transition hover:text-ink"
                          >
                            {column.header}
                            <span className="text-[10px] tracking-normal text-ink-faint">
                              {sortState?.key === column.key ? (sortState.direction === 'asc' ? '▲' : '▼') : '↕'}
                            </span>
                          </button>
                        ) : (
                          column.header
                        )}
                        {column.tip ? <HelpTip content={column.tip} label={`About ${headerLabel}`} /> : null}
                      </span>
                    </th>
                  )
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-rule bg-paper-raised">
              {shouldVirtualize ? (
                <tr aria-hidden="true">
                  <td colSpan={columns.length} style={{ height: virtualWindow.offsetY, padding: 0, border: 0 }} />
                </tr>
              ) : null}
              {renderedRows.map((row, localIndex) => {
                const index = shouldVirtualize ? virtualWindow.start + localIndex : localIndex
                return (
                  <tr
                    key={getRowKey(row, index)}
                    className={`transition ${onRowClick ? 'cursor-pointer' : ''} ${
                      typeof getRowStyle === 'function'
                        ? 'brand-row hover:brightness-[0.97]'
                        : 'hover:bg-paper-deep/70'
                    } ${typeof rowClassName === 'function' ? rowClassName(row, index) : rowClassName}`}
                    style={typeof getRowStyle === 'function' ? getRowStyle(row, index) : undefined}
                    onClick={onRowClick ? () => onRowClick(row, index) : undefined}
                  >
                    {columns.map((column, columnIndex) => (
                      <td
                        key={column.key}
                        className={`px-3 py-2.5 align-top text-sm ${typeof getRowStyle === 'function' ? '' : 'text-ink'} ${column.cellClassName || ''}`}
                        style={
                          typeof getRowStyle === 'function' && columnIndex === 0
                            ? {
                                paddingLeft:
                                  'calc(0.75rem + (var(--brand-bar-count, 0) * var(--brand-bar-size, 0px)))',
                              }
                            : undefined
                        }
                      >
                        {column.render ? column.render(row, index) : row[column.key]}
                      </td>
                    ))}
                  </tr>
                )
              })}
              {shouldVirtualize ? (
                <tr aria-hidden="true">
                  <td
                    colSpan={columns.length}
                    style={{
                      height: Math.max(0, virtualWindow.totalHeight - virtualWindow.offsetY - renderedRows.length * ROW_HEIGHT_PX),
                      padding: 0,
                      border: 0,
                    }}
                  />
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export default DataTable
