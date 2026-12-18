import { useSyncExternalStore } from 'react';

// Phone and tablet layout (1099px and below), kept in sync with the CSS breakpoint as the window resizes.
const compactQuery = typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia('(max-width: 1099px)') : null;
const subscribeCompact = (callback: () => void) => {
  compactQuery?.addEventListener('change', callback);
  return () => compactQuery?.removeEventListener('change', callback);
};

export const useCompactLayout = () => useSyncExternalStore(subscribeCompact, () => compactQuery?.matches ?? false, () => false);

// The context panel also crosses the phone/tablet boundary while still compact.
const tabletQuery = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  ? window.matchMedia('(min-width: 768px) and (max-width: 1099px)') : null;
const subscribeTablet = (callback: () => void) => {
  tabletQuery?.addEventListener('change', callback);
  return () => tabletQuery?.removeEventListener('change', callback);
};
export const useTabletLayout = () => useSyncExternalStore(subscribeTablet, () => tabletQuery?.matches ?? false, () => false);
