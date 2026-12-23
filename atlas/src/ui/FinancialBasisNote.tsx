import { useEffect, useState } from 'react';
import { z } from 'zod';
import { reportUrl } from '../report/loadReport';

const date = z.iso.date();
const schema = z.object({
  version: z.literal(1), checkedOn: date,
  symbols: z.record(z.string(), z.object({ count: z.number().int().positive(), latest: date })),
});
type Review = z.infer<typeof schema>;
export function basisNote(data: unknown, symbol: string): string | null {
  const parsed = schema.safeParse(data);
  if (!parsed.success) return 'EPS 核對清單暫無法取得。';
  return wording(parsed.data, symbol);
}
function wording(data: Review, symbol: string) {
  const item = Object.hasOwn(data.symbols, symbol) ? data.symbols[symbol] : undefined;
  return item ? `EPS 待核對：歷史財報有 ${item.count} 期尚待確認（最近一期 ${item.latest}）。` : null;
}

let cached: { url: string; until: number; request: Promise<Review | null> } | undefined;
function load() {
  const url = new URL('audits/financials/basis-review-symbols.json', reportUrl()).href;
  const now = Date.now();
  if (cached?.url === url && cached.until > now) return cached.request;
  const request = fetch(url, { cache: 'no-cache', signal: AbortSignal.timeout(8_000) })
    .then(async response => response.ok ? schema.parse(await response.json()) : null)
    .catch(() => null);
  const entry = { url, until: now + 15 * 60_000, request };
  cached = entry;
  void request.then(result => { if (!result) entry.until = now + 60_000; });
  return request;
}

/** Only mounted when the existing stock P/E explanation is opened. No market/quote requests. */
export function FinancialBasisNote({ symbol }: { symbol: string }) {
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    void load().then(data => { if (active) setMessage(data ? wording(data, symbol) : 'EPS 核對清單暫無法取得。'); });
    return () => { active = false; };
  }, [symbol]);
  return message ? <p data-testid="valuation-basis-review">{message}</p> : null;
}
