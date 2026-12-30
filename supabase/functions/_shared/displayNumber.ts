/** Decimal shifts avoid binary rounding at values such as 6.85 and 0.05. */
export function displayRounded(value: number, digits: number): number {
  const shift = (n: number, by: number) => {
    const [mantissa, exponent = '0'] = n.toString().split('e');
    return Number(`${mantissa}e${Number(exponent) + by}`);
  };
  const shifted = shift(Math.abs(value), digits);
  if (!Number.isFinite(shifted)) return value;
  return Math.sign(value) * shift(Math.round(shifted), -digits);
}

export function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const rounded = displayRounded(value, digits) || 0;
  return `${rounded > 0 ? '+' : ''}${rounded.toFixed(digits)}%`;
}
