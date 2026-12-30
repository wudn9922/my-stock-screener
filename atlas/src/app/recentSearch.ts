export interface RecentSearch { symbol: string; name: string }

export const bareTaiwanCode = (symbol: string) => /^[0-9]{4,6}[A-Z]?$/.test(symbol);
export const recentNeedsName = ({ symbol, name }: RecentSearch) =>
  !name.trim() || [symbol, symbol.split('.')[0], '直接開啟代號'].includes(name.trim());

/** Preserve recency, but combine old bare-code and canonical records after their exchange is known.
 * Different exchanges are never aliases. Unknown legacy rows survive an offline directory. */
export function normalizedRecent(entries: readonly RecentSearch[], directory: readonly RecentSearch[] = []): RecentSearch[] {
  const wanted = new Set(entries.map(entry => entry.symbol.trim().toUpperCase().split('.')[0]));
  const symbols = new Map<string, Set<string>>();
  const names = new Map<string, string>();
  for (const entry of [...entries, ...directory]) {
    const symbol = entry.symbol.trim().toUpperCase();
    const code = symbol.split('.')[0]!;
    if (!wanted.has(code)) continue;
    if (/^[0-9]{4,6}[A-Z]?\.TWO?$/.test(symbol)) {
      const forms = symbols.get(code) ?? new Set<string>();
      forms.add(symbol);
      symbols.set(code, forms);
    }
    if (!recentNeedsName({ symbol, name: entry.name })) names.set(symbol, entry.name.trim());
  }
  const result = new Map<string, RecentSearch>();
  for (const entry of entries) {
    const raw = entry.symbol.trim().toUpperCase();
    if (!raw) continue;
    const forms = bareTaiwanCode(raw) ? symbols.get(raw) : undefined;
    const symbol = forms?.size === 1 ? [...forms][0]! : raw;
    if (!result.has(symbol))
      result.set(symbol, { symbol, name: names.get(symbol) ?? names.get(raw) ?? symbol });
  }
  return [...result.values()].slice(0, 10);
}
