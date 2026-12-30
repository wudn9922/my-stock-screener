const POSTGREST_PAGE_SIZE = 1000;

/** Read a complete, keyset-ordered set. A full set needs a one-row overflow probe. */
export async function readBoundedPages<T>(
  maxRows: number,
  keyOf: (row: T) => string,
  fetchPage: (after: string | undefined, limit: number) => Promise<T[] | null>,
): Promise<T[] | null> {
  const rows: T[] = [];
  const keys = new Set<string>();
  let after: string | undefined;
  for (;;) {
    const remaining = maxRows - rows.length;
    const limit = Math.min(POSTGREST_PAGE_SIZE, remaining || 1);
    const page = await fetchPage(after, limit);
    if (!Array.isArray(page) || page.length > limit) throw new Error("Invalid row page");
    // Null is a limit violation, not a successful partial list.
    if (remaining === 0) return page.length ? null : rows;
    for (const row of page) {
      const key = keyOf(row);
      if (typeof key !== "string" || !key || keys.has(key)) throw new Error("Invalid row page key");
      keys.add(key);
      rows.push(row);
      after = key;
    }
    if (page.length < limit) return rows;
  }
}
