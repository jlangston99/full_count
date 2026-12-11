/*
 * FILE GUIDE — LogoMissingBanner.jsx
 * What this is: Warning when logo PNG files are missing on disk.
 * What the user sees: Yellow alert listing entities needing folder-specific
 *   static/logos/{folder}/ files (from API expected_path).
 * API endpoints: GET /api/logos/missing
 */
// --- Section: Imports ---
import { useJson } from '../lib/api.js'
import { StatusBanner } from './AuthoringKit.jsx'

/**
 * Warning banner listing entities missing logo PNG files.
 */
function LogoMissingBanner() {
  const missing = useJson('/api/logos/missing')

  if (missing.loading || missing.error || !missing.data?.count) {
    return null
  }

  const previewItems = missing.data.items.slice(0, 6)
  const preview = previewItems.map((item) => item.name).join(', ')
  const remainder = missing.data.count > 6 ? ` (+${missing.data.count - 6} more)` : ''
  const folderPaths = [
    ...new Set(
      previewItems.map(
        (item) => item.expected_path || (item.folder ? `static/logos/${item.folder}/` : 'static/logos/'),
      ),
    ),
  ]
  const folderText = folderPaths.join(' or ')

  return (
    <StatusBanner
      tone="warning"
      title={`${missing.data.count} logo${missing.data.count === 1 ? '' : 's'} missing`}
      message={`Add PNG files under ${folderText} for: ${preview}${remainder}. Nations use static/logos/nations/ (e.g. Canada_b90b2e_ffffff.png). Entities can have main, small, insig, wordmark, alt, and/or throwback variants, plus optional _home / _away tags.`}
    />
  )
}

export default LogoMissingBanner
