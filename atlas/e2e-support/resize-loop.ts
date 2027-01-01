import type { BrowserContext, TestInfo } from '@playwright/test';

const TAG = '[resize-loop]';

/**
 * "ResizeObserver loop completed with undelivered notifications" names neither the element nor the code. When a
 * page reports one, log the sizes delivered just before it and the observed elements whose size differs from what
 * they were last told (the ones that moved during delivery), so a failed run in CI says what to fix.
 * It changes nothing about what a test sees or asserts.
 */
export async function traceResizeLoops(context: BrowserContext, info: TestInfo) {
  const found: string[] = [];
  context.on('console', message => { if (message.text().startsWith(TAG)) found.push(message.text()); });
  await context.addInitScript(tag => {
    if (typeof ResizeObserver === 'undefined') return;
    const Native = ResizeObserver;
    const delivered = new Map<Element, string>();
    const recent: string[] = [];
    const size = (element: Element) => {
      const box = element.getBoundingClientRect();
      return `${Math.round(box.width * 100) / 100}x${Math.round(box.height * 100) / 100}`;
    };
    const label = (element: Element) => `${element.tagName.toLowerCase()}.${(element.getAttribute('class') ?? '').trim().split(/\s+/).join('.')}`;
    window.ResizeObserver = class extends Native {
      constructor(callback: ResizeObserverCallback) {
        super((entries, observer) => {
          for (const { target } of entries) {
            const now = size(target);
            recent.push(`${label(target)} ${delivered.get(target) ?? 'new'} -> ${now}`);
            delivered.set(target, now);
          }
          recent.splice(0, recent.length - 12);
          callback(entries, observer);
        });
      }
    };
    addEventListener('error', event => {
      if (!event.message.startsWith('ResizeObserver loop')) return;
      const moved = [...delivered].filter(([element, old]) => element.isConnected && size(element) !== old)
        .map(([element, old]) => `${label(element)} ${old} -> ${size(element)}`);
      console.debug(`${tag} moved during delivery: ${moved.join(' | ') || 'none left'}\n  delivered before it: ${recent.join(' | ')}`);
    });
  }, TAG);
  return async () => {
    if (found.length && info.errors.length) {
      console.log(found.join('\n'));
      await info.attach('resize-loop.txt', { body: found.join('\n'), contentType: 'text/plain' });
    }
  };
}
