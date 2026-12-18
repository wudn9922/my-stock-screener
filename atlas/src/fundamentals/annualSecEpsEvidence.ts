interface AnnualSecEvidence {
  fiscalYear: number; end: string; filed: string; vendorEnd: string; diluted: number; basic: number; link: string;
  quarters: readonly (readonly [date: string, diluted: number])[];
}
// Explicit receipts, separate from ticker-agnostic matching. The exact fiscal
// dates and original EPS alongside this annual filing form the witness.
export const checkedAnnualSecEps: Readonly<Record<string, readonly AnnualSecEvidence[]>> = {
  AAPL: [{ fiscalYear: 2026, end: '2026-09-26', filed: '2026-11-03', vendorEnd: '2026-09-30',
    diluted: 8.98, basic: 9.01, link: 'https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm',
    quarters: [['2025-12-27', 2.84], ['2026-03-28', 2.01], ['2026-06-27', 2.02], ['2026-09-26', 2.10]] }],
};
