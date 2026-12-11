/*
 * FILE GUIDE — entityPath.js
 * What this is: Shared path helpers for entity detail routes.
 * What the user sees: Consistent navigation targets for entity links.
 * API endpoints: None
 */

/**
 * Resolve a detail path for a known entity type.
 * Nation almanac uses Nation.id (`/nations/:nationId`).
 * National team roster uses Team.id (`/teams/:teamId`).
 */
export function entityPath(type, id) {
  if (id == null || id === '') {
    return null
  }
  switch (type) {
    case 'team':
      return `/teams/${id}`
    case 'nation':
      return `/nations/${id}`
    case 'player':
      return `/players/${id}`
    case 'league':
      return `/leagues/${id}`
    case 'tournament':
      return `/tournaments/${id}`
    case 'park':
    case 'ballpark':
      return `/parks/${id}`
    default:
      return null
  }
}
