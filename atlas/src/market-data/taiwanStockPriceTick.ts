// TWSE Operating Rules art. 62 / TPEx mainboard ordinary-stock increments.
// Callers must establish stock eligibility; funds, warrants and indices differ.
export function roundTaiwanStockPrice(price: number): number {
  if (!Number.isFinite(price) || price <= 0) return price;
  const step = price < 10 ? 0.01 : price < 50 ? 0.05 : price < 100 ? 0.1 : price < 500 ? 0.5 : price < 1000 ? 1 : 5;
  const units = price / step;
  return Number((Math.max(1, Math.round(units + Number.EPSILON * units)) * step).toFixed(2));
}
