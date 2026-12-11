/*
 * FILE GUIDE — LogoBadge.jsx
 * What this is: Entity logo with fallback initials and brand gradient.
 * What the user sees: Rounded logo images beside team and league names.
 * API endpoints: None; loads static PNGs from backend
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'

import { buildLogoAttemptChain, claimEntityLogoPath } from '../lib/logoUsage.js'
import {
  getBrandColors,
  initials,
  LOADING_LOGO_PATH,
  pickLogoPath,
  resolveAssetUrl,
} from '../lib/format.js'


// --- Section: Constants ---
const SIZE_CLASSES = {
  header: 'h-8 w-8 text-[10px]',
  game: 'h-8 w-8 text-[10px]',
  xs: 'h-8 w-8 text-[10px]',
  sm: 'h-10 w-10 text-xs',
  md: 'h-14 w-14 text-sm',
  lg: 'h-[4.5rem] w-[4.5rem] text-lg',
}

/**
 * Placeholder spinning logo shown while entity data loads.
 */
function LoadingLogoBadge({ size = 'md' }) {
  return (
    <div className={`relative shrink-0 ${SIZE_CLASSES[size] || SIZE_CLASSES.md}`}>
      <img src={LOADING_LOGO_PATH} alt="" className="h-full w-full object-contain" />
    </div>
  )
}

/**
 * Try loading logo URLs in order; fall back to initials on failure.
 */
function LogoBadgeImage({ entity, label, logoPath, size = 'md', shape = 'rounded-2xl' }) {
  const [attemptIndex, setAttemptIndex] = useState(0)
  const [failed, setFailed] = useState(false)
  const name = label || entity?.display_name || entity?.name || entity?.abbreviation || 'OT'
  const preferredPath =
    size === 'header'
      ? logoPath || pickLogoPath(entity, 'header')
      : claimEntityLogoPath(entity, size, logoPath)
  const attemptChain = useMemo(
    () => buildLogoAttemptChain(entity, size, preferredPath, { locked: Boolean(logoPath) }),
    [entity, size, preferredPath, logoPath],
  )
  const activePath = attemptChain[attemptIndex] || null
  const assetUrl = useMemo(() => resolveAssetUrl(activePath), [activePath])
  const colors = getBrandColors(entity)
  const hasLogo = Boolean(assetUrl && !failed)
  function handleImageError() {
    const nextIndex = attemptIndex + 1
    if (nextIndex < attemptChain.length) {
      setAttemptIndex(nextIndex)
      return
    }
    setFailed(true)
  }

  return (
    <div
      className={`relative shrink-0 ${SIZE_CLASSES[size] || SIZE_CLASSES.md} ${
        hasLogo
          ? ''
          : `${shape} overflow-hidden border border-white/10 shadow-lg shadow-black/20`
      }`}
      style={
        hasLogo
          ? undefined
          : {
              background: `linear-gradient(135deg, ${colors.primary} 0%, ${colors.secondary} 100%)`,
            }
      }
    >
      {hasLogo ? (
        <img
          key={assetUrl}
          src={assetUrl}
          alt={name}
          onError={handleImageError}
          className="h-full w-full object-contain"
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center font-black uppercase tracking-[0.24em] text-white/95">
          {initials(name)}
        </div>
      )}
    </div>
  )
}

/**
 * Public logo badge component — picks size, shape, and image chain.
 */
function LogoBadge(props) {
  if (props.loading || props.entity?._loading) {
    return <LoadingLogoBadge size={props.size} />
  }

  const resetKey = [
    props.logoPath,
    props.size,
    props.entity?.id,
    props.entity?.logo_path,
    JSON.stringify(props.entity?.logo_paths || {}),
  ].join('|')

  return <LogoBadgeImage key={resetKey} {...props} />
}

export default LogoBadge
