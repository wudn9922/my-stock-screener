/** The symbol AND exchange identify a world index: 000001.SZ is a stock, not the Shanghai Composite. */
export const MAINLAND_WORLD_INDICES = ['000001.SS', '000300.SS', '399001.SZ', '399006.SZ'] as const;
export const MAINLAND_INDEX_PATTERN = MAINLAND_WORLD_INDICES.map(symbol => symbol.replace('.', '\\.')).join('|');
export const MAINLAND_INDEX_REGEX = new RegExp(`^(?:${MAINLAND_INDEX_PATTERN})$`);
