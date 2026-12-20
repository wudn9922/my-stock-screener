// Vite materializes this before module resolution. A direct tsc -b also knows
// the input type in a clean checkout (generated fixtures are never committed).
declare module '*compiled-kline-quarantine.json' {
  export const quarantined: { symbol: string; date: string; reason?: string }[];
}
