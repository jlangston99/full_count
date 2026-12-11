/*
 * FILE GUIDE — LogoUsageScope.jsx
 * What this is: A wrapper that resets per-page logo variant tracking before each render.
 * What the user sees: Team logos pick different variants (main, small, insig) without repeating the same image twice on one screen.
 * API endpoints: None.
 */
// --- Section: Imports ---
import { resetLogoUsageFrame } from '../lib/logoUsage.js'

// --- Section: Logo usage scope ---
/**
 * Reset the logo "already used" map, then render children.
 * Plain: each full page load gets a fresh pool of logo variants to choose from.
 */
export function LogoUsageScope({ children }) {
  resetLogoUsageFrame()
  return children
}

export default LogoUsageScope
