import { palette } from '../src/app/palette';

// Resolve the public series colors outside the page. Match the pixels painted
// on canvas, not per-series state or chart configuration in the browser.
const rgb = (hex: string) => [1, 3, 5].map(i => Number.parseInt(hex.slice(i, i + 2), 16)) as [number, number, number];
export const directional = { red: rgb(palette.red), green: rgb(palette.green) };
export const peHistory = rgb(palette.accent);
