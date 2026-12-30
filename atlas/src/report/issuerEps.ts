import { z } from 'zod';
import { reportUrl } from './loadReport';
import { forgetOptionalArtifactMissing, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';

/** Adjusted diluted EPS as US companies print it in their own earnings releases (scripts/build_adjusted_eps_us.py). */
const schema = z.object({
  version: z.literal(1),
  stocks: z.record(z.string(), z.array(z.tuple([z.iso.date(), z.number()]))),
});
export interface IssuerEps { end: string; actual: number }

export function issuerEpsFor(raw: unknown, symbol: string): IssuerEps[] {
  const file = schema.safeParse(raw).data;
  return file && Object.hasOwn(file.stocks, symbol) ? file.stocks[symbol]!.map(([end, actual]) => ({ end, actual })) : [];
}

let loaded: Promise<unknown> | null = null;
/** Empty whenever the file is absent, unreadable or unreachable; a failed read is tried again on the next page. */
export async function loadIssuerEps(symbol: string): Promise<IssuerEps[]> {
  const url = new URL('adjusted-eps/us-view.json', reportUrl()).href;
  if (wasOptionalArtifactMissing(url)) return [];
  loaded ??= fetch(url, { cache: 'no-cache' }).then(async (response) => {
    if (response.status === 404) rememberOptionalArtifactMissing(url);
    else if (response.ok) forgetOptionalArtifactMissing(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json() as Promise<unknown>;
  }).catch(() => { loaded = null; return null; });
  return issuerEpsFor(await loaded, symbol);
}
