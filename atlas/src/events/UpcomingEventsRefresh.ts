import type { UpcomingEvents } from './UpcomingEvents';

export type UpcomingEventsRefreshState = {
  data: UpcomingEvents | null;
  status: 'loading' | 'ready' | 'failed';
};

export const initialUpcomingEventsRefresh: UpcomingEventsRefreshState = { data: null, status: 'loading' };

/** Keep the last validated public report, including an empty report, until a new one succeeds. */
export async function refreshUpcomingEvents(
  load: (signal: AbortSignal) => Promise<UpcomingEvents>,
  signal: AbortSignal,
  update: (change: (current: UpcomingEventsRefreshState) => UpcomingEventsRefreshState) => void,
): Promise<void> {
  if (signal.aborted) return;
  update(current => ({ ...current, status: 'loading' }));
  try {
    const data = await load(signal);
    if (!signal.aborted) update(() => ({ data, status: 'ready' }));
  } catch {
    if (!signal.aborted) update(current => ({ ...current, status: 'failed' }));
  }
}
