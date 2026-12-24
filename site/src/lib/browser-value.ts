import { useSyncExternalStore } from 'react'

const neverChanges = () => () => {}

/**
 * Reads a value only the browser knows, such as the page URL.
 *
 * The pages are prerendered, and React expects the first browser render to match
 * that HTML. This returns `prerendered` for that render and the real value next.
 */
export function useBrowserValue<T extends string | boolean>(
  read: () => T,
  prerendered: T,
  subscribe: (onChange: () => void) => () => void = neverChanges,
): T {
  return useSyncExternalStore(subscribe, read, () => prerendered)
}
