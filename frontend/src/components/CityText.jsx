/*
 * FILE GUIDE — CityText.jsx
 * What this is: Shared city/location text role (SIM-513).
 * What the user sees: City copy uses semantic muted text, never team palette or opacity.
 * API endpoints: None
 */
import { brandCityTextStyle } from '../lib/format.js'
import { cityTextClassName } from '../lib/cityText.js'

/**
 * Render a city/location string with the shared semantic city role.
 * Brand rows/panels set --brand-city-text; everywhere else falls back to --city-text.
 * Inline style keeps the brand override ahead of generated utility classes.
 */
function CityText({ as: Tag = 'span', className = '', style, children, ...props }) {
  if (children == null || children === '') {
    return null
  }
  return (
    <Tag
      className={cityTextClassName(className)}
      style={{ ...brandCityTextStyle(), ...style }}
      {...props}
    >
      {children}
    </Tag>
  )
}

export default CityText