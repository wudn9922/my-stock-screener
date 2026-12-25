import { useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { sitePreferences } from '../app/sitePreferences';

const phoneQuery = typeof window !== 'undefined' ? window.matchMedia?.('(max-width: 600px)') : null;
const subscribe = (notify: () => void) => {
  phoneQuery?.addEventListener('change', notify);
  return () => phoneQuery?.removeEventListener('change', notify);
};
const OVERSCAN = 8;
/** Extra row height for 美股熱門's tag and reason line (matches screener-cards.css). */
export const HOT_LINE_HEIGHT = 22;

export function useScreenerViewport(active: boolean, count: number, resetKey: string, extraRowHeight = 0) {
  const phone = useSyncExternalStore(subscribe, () => phoneQuery?.matches ?? false, () => false);
  const density = useSyncExternalStore(sitePreferences.subscribe, () => sitePreferences.get().screenerDensity ?? 'detail');
  const cards = phone && density === 'detail';
  const rowHeight = (cards ? 100 : density === 'compact' ? 48 : 64) + extraRowHeight;
  const [list, listRef] = useState<HTMLDivElement | null>(null);
  const [scroll, setScroll] = useState({ top: 0, height: 600 });
  const lastKey = useRef(resetKey);
  useLayoutEffect(() => {
    if (!active || !list) return;
    const body = list.closest<HTMLElement>('.screener-body');
    const tools = body?.querySelector<HTMLElement>('.screener-tools');
    const head = body?.querySelector<HTMLElement>('.screener-head');
    const owner = list.closest<HTMLElement>('#main');
    if (!owner) return;
    // The site shell scrolls, not a nested pane, at every width. Translate its viewport into
    // list coordinates, even after changes to chips, open comparisons or the dock.
    const offset = () => owner.getBoundingClientRect().top - list.getBoundingClientRect().top;
    const measure = () => {
      const top = Math.max(0, offset());
      const height = owner.clientHeight || 600;
      setScroll(prev => Math.abs(prev.top - top) < rowHeight / 2 && prev.height === height ? prev : { top, height });
    };
    const resize = () => {
      if (tools) body?.style.setProperty('--screener-tools-height', tools.offsetHeight + 'px');
      measure();
    };
    if (lastKey.current !== resetKey) {
      const hidden = offset() + (tools?.offsetHeight ?? 0) + (head?.offsetHeight ?? 0);
      if (hidden > 0) owner.scrollTop -= hidden;
      lastKey.current = resetKey;
    }
    resize();
    owner.addEventListener('scroll', measure, { passive: true });
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    for (const target of [owner, body, tools, list]) if (target) observer?.observe(target);
    return () => {
      owner.removeEventListener('scroll', measure);
      observer?.disconnect();
    };
  }, [active, list, resetKey, rowHeight]);

  const start = Math.max(0, Math.min(count, Math.floor(scroll.top / rowHeight)) - OVERSCAN);
  const end = Math.min(count, Math.ceil((scroll.top + scroll.height) / rowHeight) + OVERSCAN);
  return { cards, density, rowHeight, listRef, start, end };
}
