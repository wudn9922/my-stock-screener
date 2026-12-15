import type { WorldAsset } from '../report/research';

const taipeiDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit' });

/** Dated quote reported by the USD/TWD source, separate from completed OHLC. */
export function currentTaiwanFxReference(asset: WorldAsset, now = Date.now()) {
  const ref = asset.referenceQuote;
  if (asset.symbol !== 'FX-USDTWD' || asset.status !== 'ok' || !ref || !asset.asOf || ref.asOf <= asset.asOf) return;
  const time = Date.parse(ref.observedAt);
  if (!Number.isFinite(time) || time > now || taipeiDate.format(time) !== ref.asOf || taipeiDate.format(now) !== ref.asOf) return;
  return ref;
}

export function assetSnapshotDates(assets: readonly (WorldAsset | undefined)[]): string | null {
  const days = assets.filter(asset => !!asset?.candlePath).flatMap(asset => asset?.asOf ? [asset.asOf] : []).sort();
  return !days.length ? null : days[0] === days.at(-1) ? days[0]! : `${days[0]}～${days.at(-1)}`;
}
