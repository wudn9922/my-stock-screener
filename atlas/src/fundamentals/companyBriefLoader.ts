import { PUBLIC_BASE } from '../app/HostingMode';

export const COMPANY_OVERVIEW_MAX_BYTES = 300_000;
const CATALOG_TTL_MS = 30 * 60 * 1000;
const NEGATIVE_TTL_MS = 60 * 1000;
const CIK = /^[1-9]\d{0,9}$/;
const SYMBOL = /^[A-Z0-9][A-Z0-9.-]{0,15}$/;
const SEC_DOCUMENT = /^\/Archives\/edgar\/data\/([1-9]\d{0,9})\/\d{18}\/[^/%?#]+\.html?$/;
const ANNUAL_FORMS = new Set(['10-K', '20-F', '40-F']);
// Grandfather only the verified non-SEC sources moved directly from #694.
const LEGACY_CIK = new Set(['1046179', '1045810', '789019', '19617', '937966']);
const LEGACY_TW = new Set(['2454.TW', '2308.TW', '6488.TWO']);

// Exact public issuer filing reviewed for each locally written Taiwan brief. Do not
// accept an unrelated URL from a catalog or use an industry code as a description.
const TW_ISSUER_FILINGS: Readonly<Record<string, string>> = {
  '9933.TW': 'https://www.ctci.com/www/ctci2022/upload/page/PG1304-F1.pdf#page=107',
};

type JsonRecord = Record<string, unknown>;
export interface CompanyBrief {
  category: string;
  summary: string;
  source: { label: string; href: string };
}

const object = (value: unknown): value is JsonRecord => typeof value === 'object' && value !== null && !Array.isArray(value);
const own = (value: unknown, key: string) => object(value) && Object.hasOwn(value, key) ? value[key] : undefined;
const shortText = (value: unknown, max: number): value is string =>
  typeof value === 'string' && value.trim().length > 0 && [...value].length <= max && !Array.from(value).some(char => char.charCodeAt(0) < 32 || char === String.fromCharCode(127));
function day(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(value + 'T00:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}
function https(value: unknown): URL | undefined {
  if (typeof value !== 'string') return;
  try {
    const link = new URL(value);
    if (link.protocol === 'https:' && !link.username && !link.password && !link.port) return link;
  } catch { /* A broken source is ineligible. */ }
}
function parseBrief(raw: unknown, key: string, allowLegacy: boolean): CompanyBrief | undefined {
  if (!object(raw) || !shortText(raw.issuerName, 200) || !shortText(raw.category, 60)
      || !shortText(raw.summary, 180) || !day(raw.checkedAt)) return;
  const { category, summary } = raw;
  if (raw.kind === 'tw-annual') {
    if (!Object.hasOwn(TW_ISSUER_FILINGS, key) || raw.href !== TW_ISSUER_FILINGS[key]
        || !shortText(raw.sourceLabel, 120)) return;
    return { category, summary, source: { label: raw.sourceLabel, href: TW_ISSUER_FILINGS[key]! } };
  }
  if (raw.kind === 'legacy') {
    if (!allowLegacy || !object(raw.source) || !shortText(raw.source.label, 120)
        || typeof raw.source.href !== 'string' || !https(raw.source.href)) return;
    return { category, summary, source: { label: raw.source.label, href: raw.source.href } };
  }
  const { form, filedAt, href, section } = raw;
  if (typeof form !== 'string' || !ANNUAL_FORMS.has(form) || !day(filedAt)
      || filedAt > raw.checkedAt || !shortText(section, 120) || typeof href !== 'string') return;
  const url = https(href);
  if (url?.hostname !== 'www.sec.gov' || url.search || url.hash || SEC_DOCUMENT.exec(url.pathname)?.[1] !== key) return;
  return { category, summary, source: { label: `年報（Form ${form}，${filedAt}）`, href } };
}
async function jsonWithinLimit(response: Response): Promise<JsonRecord | undefined> {
  if (!response.ok || Number(response.headers.get('Content-Length')) > COMPANY_OVERVIEW_MAX_BYTES || !response.body) return;
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let bytes = 0, raw = '';
  try {
    for (;;) {
      const part = await reader.read();
      if (part.done) break;
      bytes += part.value.byteLength;
      if (bytes > COMPANY_OVERVIEW_MAX_BYTES) {
        await reader.cancel();
        return;
      }
      raw += decoder.decode(part.value, { stream: true });
    }
    const parsed: unknown = JSON.parse(raw + decoder.decode());
    if (object(parsed) && parsed.version === 1) return parsed;
  } finally {
    reader.releaseLock();
  }
}
export function createCompanyBriefLoader(fetcher: typeof fetch = globalThis.fetch, base = PUBLIC_BASE) {
  const cache = new Map<string, { expires: number; pending: Promise<JsonRecord | undefined> }>();
  function get(file: string) {
    const now = Date.now();
    const prior = cache.get(file);
    if (prior && prior.expires > now) return prior.pending;
    const entry = { expires: Infinity, pending: Promise.resolve<JsonRecord | undefined>(undefined) };
    entry.pending = Promise.resolve()
      .then(() => fetcher(`${base.replace(/\/$/, '')}/company-overview/${file}`))
      .then(jsonWithinLimit)
      .catch(() => undefined)
      .then(result => {
        entry.expires = Date.now() + (result ? CATALOG_TTL_MS : NEGATIVE_TTL_MS);
        return result;
      });
    cache.set(file, entry);
    return entry.pending;
  }
  return async (symbol: string): Promise<CompanyBrief | undefined> => {
    if (!SYMBOL.test(symbol)) return;
    const index = await get('us.json');
    if (!index) return;
    const key = own(index.symbols, symbol);
    if (typeof key !== 'string' || !CIK.test(key)) {
      if (Object.hasOwn(TW_ISSUER_FILINGS, symbol)) return parseBrief(own(index.taiwan, symbol), symbol, false);
      return LEGACY_TW.has(symbol) ? parseBrief(own(index.legacyTaiwan, symbol), symbol, true) : undefined;
    }
    // The small symbol directory switches to deterministic CIK-suffix shards once
    // inline data would cross the per-file budget. Only one shard is read per issuer.
    const catalog = index.sharded === true ? await get(`us-${key.slice(-2).padStart(2, '0')}.json`) : index;
    return parseBrief(own(catalog?.issuers, key), key, LEGACY_CIK.has(key));
  };
}

export const loadCompanyBrief = createCompanyBriefLoader();
