import { describe, expect, it, vi } from 'vitest';
import {
  breakoutLinePreference, sendBreakoutLineBatch, writeListAlertSettings,
} from '../../supabase/functions/user-settings/breakoutLine';

const owner = `U${'a'.repeat(32)}`, other = `U${'b'.repeat(32)}`;
const message = { title: '測試', body: '突破', url: 'https://example.test/chart' };
const event = '00000000-0000-5000-8000-000000000001';
type Row = { settings: Record<string, unknown>; updated_at: string };

function fixture() {
  const rows = new Map<string, Row>();
  let version = 0;
  const read = vi.fn(async (key: string) => rows.get(key) ?? null);
  const write = vi.fn(async (key: string, base: Row | null, settings: Record<string, unknown>) => {
    if ((rows.get(key) ?? null) !== base) return null;
    const row = { settings, updated_at: String(++version) };
    rows.set(key, row);
    return row;
  });
  return { rows, read, write };
}

describe('per-owner LINE breakout preference', () => {
  it('never contacts LINE before opt-in, without a bound recipient, or with invalid event key', async () => {
    const db = fixture(), send = vi.fn<typeof fetch>(), recipient = vi.fn(async () => owner);
    await expect(sendBreakoutLineBatch(db, owner, recipient, 'fixture', send, event, [message])).resolves.toBe('disabled');
    expect(recipient).not.toHaveBeenCalled();
    await expect(breakoutLinePreference(db, owner, async () => false, true)).rejects.toThrow('先確認此帳號已連結 LINE');
    await breakoutLinePreference(db, owner, async () => true, true);
    await expect(sendBreakoutLineBatch(db, owner, async () => null, 'fixture', send, event, [message])).resolves.toBe('unlinked');
    await expect(sendBreakoutLineBatch(db, owner, async () => 'test-not-a-person', 'fixture', send, event, [message])).resolves.toBe('unlinked');
    await expect(sendBreakoutLineBatch(db, owner, recipient, 'fixture', send, 'not-a-valid-uuid', [message])).resolves.toBe('invalid');
    await expect(breakoutLinePreference(db, other, async () => true)).resolves.toEqual({ available: true, enabled: false, suspended: false });
    expect(send).not.toHaveBeenCalled();
  });

  it('accepts up to five, reuses the event UUID, and requires the provider receipt on conflict', async () => {
    const db = fixture();
    await breakoutLinePreference(db, owner, async () => true, true);
    const send = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 409, headers: { 'x-line-accepted-request-id': 'mock' } }))
      .mockResolvedValueOnce(new Response(null, { status: 409 }))
      .mockResolvedValueOnce(new Response(null, { status: 429 }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    const run = (count: number) => sendBreakoutLineBatch(db, owner, async () => owner, 'fixture', send, event, Array(count).fill(message));
    expect(await run(6)).toBe('invalid');
    expect(await run(5)).toBe('accepted');
    expect(await run(5)).toBe('accepted');
    expect(await run(5)).toBe('failed');
    expect(await run(5)).toBe('rate-limited');
    expect(await run(5)).toBe('unavailable');
    expect(send).toHaveBeenCalledTimes(5);
    for (const [, call] of send.mock.calls) {
      expect(call?.headers).toMatchObject({ 'X-Line-Retry-Key': event });
      expect(JSON.parse(String(call?.body))).toMatchObject({ to: owner, messages: Array(5).fill({ type: 'text' }) });
    }
  });

  it('suspends only the denied account; unrelated and legacy settings stay intact', async () => {
    const db = fixture();
    await breakoutLinePreference(db, owner, async () => true, true);
    await breakoutLinePreference(db, other, async () => true, true);
    const lists = { 'group:tw_g1': { ma: true, drawing: false } };
    await writeListAlertSettings(db, owner, { version: 1, mode: 'custom', lists });
    const send = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(null, { status: 403 }));
    const run = () => sendBreakoutLineBatch(db, owner, async () => owner, 'fixture', send, event, [message]);
    expect(await run()).toBe('forbidden');
    expect(await run()).toBe('disabled');
    expect(send).toHaveBeenCalledOnce();
    expect(db.rows.get(owner)?.settings.lists).toEqual(lists);
    expect(await breakoutLinePreference(db, owner, async () => true)).toMatchObject({ suspended: true, enabled: false });
    expect(await breakoutLinePreference(db, other, async () => true)).toMatchObject({ suspended: false, enabled: true });
    expect(await breakoutLinePreference(db, owner, async () => true, true)).toMatchObject({ suspended: false, enabled: true });
  });

  it('does not let a delayed provider response overwrite a newer explicit choice', async () => {
    const db = fixture();
    await breakoutLinePreference(db, owner, async () => true, true);
    const send = vi.fn<typeof fetch>().mockImplementation(async () => {
      await breakoutLinePreference(db, owner, async () => true, false);
      return new Response(null, { status: 403 });
    });
    expect(await sendBreakoutLineBatch(db, owner, async () => owner, 'fixture', send, event, [message])).toBe('forbidden');
    expect(await breakoutLinePreference(db, owner, async () => true)).toMatchObject({ suspended: false, enabled: false });
  });
});
