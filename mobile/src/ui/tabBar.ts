/**
 * The floating tab bar's shape, in one place.
 *
 * The tabs layout uses it, and so does any tab that hides the bar for a
 * while (the Ask conversation) and must put back exactly this afterwards.
 */

import { colors } from './theme';

export function floatingTabBar(bottomInset: number) {
  return {
    position: 'absolute' as const,
    left: 16,
    right: 16,
    bottom: Math.max(bottomInset, 8) + 6,
    marginHorizontal: 16,
    height: 66,
    paddingTop: 10,
    paddingBottom: 10,
    borderRadius: 33,
    borderTopWidth: 0,
    backgroundColor: colors.tabBar,
    elevation: 12,
    shadowColor: '#000',
    shadowOpacity: 0.25,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 8 },
  };
}

/** The bar floats, so scenes stop above it. */
export function sceneBelowTabBar(bottomInset: number) {
  return {
    backgroundColor: colors.bg,
    paddingBottom: 66 + Math.max(bottomInset, 8) + 16,
  };
}
