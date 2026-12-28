import { newsSnapshotDisplay, newsSnapshotState } from '../src/report/newsDigest';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { barronsPauseMessage, fetchNewsDigest, parseNewsDigest, publicNewsImages, staleSnapshot } from '../src/report/newsDigest';
const image = { source:'WSJ', file:'wsj-20261128-abc.jpg', snapshot:'2026-11-27T00:00:00Z', sentAt:'2026-11-28T00:00:00Z' };
const row = { generatedAt:'2026-11-28T00:00:00Z', text:'<script>文字</script>', screenshots:[image] };
afterEach(() => vi.unstubAllGlobals());
describe('news digest', () => {
  it('isolates malformed historical records and invalid paths', () => {
    const old = {...row, generatedAt:'2026-11-26T00:00:00Z'};
    expect(parseNewsDigest({version:1, latest:row, history:[null, old, {...old,screenshots:[{...image,file:'../bad.jpg'}]}]})).toEqual([row,old]);
    expect(parseNewsDigest({version:1, latest:null, history:[old]})).toEqual([old]);
    expect(() => parseNewsDigest({version:2, latest:row, history:[]})).toThrow();
    expect(() => parseNewsDigest({version:1, latest:{}, history:[]})).toThrow();
    expect(parseNewsDigest({version:1, latest:null, history:[]})).toEqual([]);
  });
  it('accepts only matching public, immutable filenames and never uses delivery as snapshot time', () => {
    const source = { file: 'docs/news/wsj-20261211-448253833c59.jpg', sentAt: image.sentAt };
    const read = (wsj: unknown) => publicNewsImages({version:1, sources:{WSJ:wsj, Other:source}});
    expect(read(source)).toEqual([{source:'WSJ',file:'wsj-20261211-448253833c59.jpg',sentAt:image.sentAt,snapshot:null}]);
    for (const file of ['../wsj-20261211-448253833c59.jpg', 'https://other.invalid/exfil.jpg', 'docs/news/barrons-20261211-448253833c59.jpg']) {
      expect(read({...source,file})).toEqual([]);
    }
    expect(() => publicNewsImages({version:2,sources:{}})).toThrow();
  });
  it('marks snapshots older than 36 hours', () => {
    expect(staleSnapshot(image, Date.parse('2026-11-28T12:00:00Z'))).toBe(false);
    expect(staleSnapshot(image, Date.parse('2026-11-28T12:00:01Z'))).toBe(true);
  });
  it('recovers only validated public screenshots after a transient network failure', async () => {
    const fetcher = vi.fn().mockRejectedValueOnce(new TypeError('network'))
      .mockResolvedValueOnce(Response.json({version:1, sources:{
        WSJ:{file:'docs/news/wsj-20261211-448253833c59.jpg', sentAt:image.sentAt},
        "Barron's":{file:'../private.jpg', sentAt:image.sentAt},
      }}));
    vi.stubGlobal('fetch', fetcher);
    const signal = new AbortController().signal;
    expect(await fetchNewsDigest(signal)).toEqual({status:'summary-error', images:[
      {source:'WSJ', file:'wsj-20261211-448253833c59.jpg', sentAt:image.sentAt, snapshot:null},
    ]});
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[1]![0].pathname).toMatch(/\/news\/state\.json$/);
    expect(fetcher.mock.calls[1]![1].signal).toBe(signal);
  });
  it('never reports unpublished for a 503 with no usable public images', async () => {
    for (const index of [new Response(null, {status:404}), new Response(null, {status:503}),
      Response.json({version:1, sources:{}})]) {
      const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, {status:503})).mockResolvedValueOnce(index);
      vi.stubGlobal('fetch', fetcher);
      await expect(fetchNewsDigest()).rejects.toThrow();
      expect(fetcher).toHaveBeenCalledTimes(2);
    }
  });
  it('does not start a fallback for a cancelled request, a denied response or a malformed digest', async () => {
    const controller = new AbortController();
    const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, {status:403}))
      .mockResolvedValueOnce(Response.json({version:2})).mockRejectedValueOnce(new DOMException('aborted', 'AbortError'));
    vi.stubGlobal('fetch', fetcher);
    await expect(fetchNewsDigest()).rejects.toThrow();
    await expect(fetchNewsDigest()).rejects.toThrow();
    controller.abort();
    await expect(fetchNewsDigest(controller.signal)).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
});

it('only loads current images with verifiable recent capture times', () => {
  const now = Date.parse('2026-12-17T11:30:00Z');
  const image = { source: 'WSJ', file: 'wsj.jpg', sentAt: '2026-12-17T11:29:00Z',
    snapshot: new Date(now - 36 * 3600000).toISOString() };
  expect(newsSnapshotDisplay(image, now)).toBe('image');
  expect(newsSnapshotDisplay(image, now + 1)).toBe('expired');
  expect(newsSnapshotDisplay({ ...image, snapshot: null }, now)).toBe('unknown');
  expect(newsSnapshotDisplay({ ...image, snapshot: '2026-12-17T12:00:00Z' }, now)).toBe('unknown');
  expect(newsSnapshotDisplay(image, now + 1, true)).toBe('image');
});

it('uses capture time for age and Taipei date, independent of publication and report selection', () => {
  const old = { ...image, source: "Barron's", snapshot: '2026-12-21T17:09:20Z', sentAt: '2026-12-28T01:00:00Z' };
  const now = Date.parse('2026-12-28T01:09:20Z');
  for (const historical of [false, true]) {
    expect(newsSnapshotState(old, now, historical)).toEqual({
      display: historical ? 'image' : 'expired', label: '6 天前的截圖 · 12/22',
      nextChange: Date.parse('2026-12-28T17:09:20Z'),
    });
    for (const snapshot of [null, 'not-a-date', '2026-12-29T01:09:20Z']) {
      expect(newsSnapshotState({ ...old, snapshot }, now, historical)).toMatchObject({ display: 'unknown', label: null });
    }
  }
  const cutoff = Date.parse(old.snapshot) + 36 * 3600000;
  expect(newsSnapshotState(old, cutoff)).toEqual({ display: 'image', label: null, nextChange: cutoff + 1 });
  expect(newsSnapshotState(old, cutoff + 1).label).toBe('1 天前的截圖 · 12/22');
});

describe('public Barron’s pause', () => {
  const last = { lastFailure: '2026-12-28T09:32:00Z', failStreak: 2, failureCode: 'archive-too-old',
    snapshot: '2026-12-22T01:09:00Z', sentAt: '2026-12-23T09:40:00Z' };
  const read = (entry: unknown) => barronsPauseMessage({ version: 1, sources: { "Barron's": entry } });
  it('reads existing archive state, ignores a stale error after recovery and never guesses a success date', () => {
    expect(read(last)).toContain('最後成功截圖 12/23；存檔日期 12/22');
    expect(read({ ...last, lastCaptureAt: '2026-12-24T17:00:00Z', lastCaptureSnapshot: '2026-12-24T01:00:00Z' }))
      .toContain('最後成功截圖 12/25；存檔日期 12/24');
    expect(read({ ...last, sentAt: undefined })).toContain('尚無成功截圖紀錄');
    expect(read({ ...last, failStreak: 0 })).toBeUndefined();
    expect(read({ ...last, failStreak: 1 })).toBeUndefined();
    expect(read({ ...last, failStreak: 1, failureCode: 'access-denied' })).toContain('拒絕存取');
    expect(read({ ...last, sentAt: '2026-12-29T00:00:00Z' })).toBeUndefined();
  });
  it('keeps the status on the independent fallback even if there is no retained file', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(Response.json({ version: 1, sources: { "Barron's": last } }));
    vi.stubGlobal('fetch', fetcher);
    expect(await fetchNewsDigest()).toEqual({ status: 'unpublished', images: [], pause: read(last) });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
