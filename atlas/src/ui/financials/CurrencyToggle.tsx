import { userStorage } from '../../auth/storage';

const KEY = 'atlas-financials-currency-v1';
/** Remembered per viewer; the filed currency unless the viewer picked dollars. */
export const readShowUsd = (): boolean => {
  try {
    return userStorage.getItem(KEY) === 'usd';
  } catch {
    return false;
  }
};
export const writeShowUsd = (usd: boolean) => {
  try {
    userStorage.setItem(KEY, usd ? 'usd' : 'filed');
  } catch {
    /* Remembering the choice is only a convenience. */
  }
};

const nameOf = (code: string) => new Intl.DisplayNames('zh-TW', { type: 'currency', fallback: 'none' }).of(code) ?? code;

/** 「幣別 人民幣｜美元」 of a foreign issuer that files in another currency; the filed currency is the default. */
export function CurrencyToggle({ currency, usd, note, onUsd }: { currency: string; usd: boolean; note: string | null; onUsd: (usd: boolean) => void }) {
  return (
    <div className="fin-range fin-currency" data-testid="fin-currency">
      <span className="fin-range-label" id="fin-currency-label">幣別</span>
      <div className="segmented compact" role="group" aria-labelledby="fin-currency-label">
        {[false, true].map((value) => (
          <button key={String(value)} type="button" className={value === usd ? 'active' : ''} aria-pressed={value === usd} onClick={() => onUsd(value)}>
            {value ? '美元' : nameOf(currency)}
          </button>
        ))}
      </div>
      {note && <span className="fin-range-note">{note}</span>}
    </div>
  );
}
