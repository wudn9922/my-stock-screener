import { useState } from 'react';
import { getStorageContextKey } from '../auth/storage';
import { formatDateTime } from '../ui/format';
import { holdingsContextApi } from './contextApi';
import { holdingsStore } from './store';

export const STATEMENT_BROKERS = [
  { key: 'cathay', label: '國泰證券', market: 'US' },
  { key: 'sinopac', label: '永豐證券', market: 'TW' },
  { key: 'kgi', label: '凱基證券（格式收集中）', market: null },
] as const;
export const marketLabel = (market: 'TW' | 'US') => (market === 'US' ? '美股' : '台股');
export interface StatementStatus {
  links: { accountId: string; broker: string; market: 'TW' | 'US'; pending: number }[];
  unlinkedPending: number;
  messages: { broker: string | null; receivedAt: string | null; reportDate: string | null; status: string; trades: number; processedAt: string }[];
}
interface ApplyResult {
  status: string;
  applied?: number;
  missingCost?: number;
  symbol?: string;
  tradeDate?: string;
  /** holdings.statement.skip only. */
  trades?: number;
  snapshots?: number;
  through?: string;
}
const MESSAGES: Record<string, string> = {
  ok: '已套用',
  skipped: '包含略過的晚到資料，該部分未計入持股',
  partial: '成交已套用，庫存未能讀取（修正後自動重讀）',
  'no-account': '成交已保存，尚未連結帳戶',
  'out-of-order': '對帳單順序衝突，此帳戶的待處理資料未套用；請依交易日期核對成交、庫存與均價',
  oversell: '賣出股數超過帳上持股，已暫停套用',
  conflict: '持股剛被修改，請按「立即套用」重試',
  forbidden: '雲端儲存未授權，未更新持股',
  password: 'PDF 密碼不正確，未讀取',
  unrecognized: '內容無法完整辨識，未更新持股',
  unsupported: '尚未支援此券商或版面',
  ignored: '不是對帳單，已略過',
  service: '服務暫時無法使用',
};
const label = (code: string) => MESSAGES[code] ?? MESSAGES.service!;
const brokerName = (key: string | null) => STATEMENT_BROKERS.find((b) => b.key === key)?.label.replace(/（.*$/, '') ?? '—';

export function applyText(result: ApplyResult): string {
  if (result.status === 'ok')
    return (
      (result.applied ? `已套用 ${result.applied} 筆成交。` : '沒有待套用的成交。') +
      (result.missingCost ? `有 ${result.missingCost} 檔庫存沒有成本資料，請用「修正持股」補上平均成本。` : '')
    );
  if (result.status === 'skipped')
    return (
      `已略過 ${result.trades ?? 0} 筆成交、${result.snapshots ?? 0} 份庫存，持股未變更。` +
      `請用「修正持股」把股數與平均成本改成券商${result.through ? ` ${result.through.replaceAll('-', '/')} ` : '最新'}對帳單的數字，之後的對帳單會照常套用。`
    );
  if (result.status === 'out-of-order')
    return (
      `${[result.tradeDate?.replaceAll('-', '/'), result.symbol].filter(Boolean).join(' ')} 對帳單晚到，與已套用的資料順序衝突，此帳戶暫停套用，持股未變更。`.trim() +
      '請依交易日期核對；確認後按「略過晚到資料」，再用「修正持股」改成券商最新對帳單的數字。'
    );
  if (result.status === 'oversell')
    return `${result.tradeDate ?? ''} ${result.symbol ?? ''} 賣出股數超過帳上持股，已暫停套用。請用「修正持股」補上該檔在這筆成交前的持股，再按「立即套用」。`.trim();
  return label(result.status) + '。';
}

/** Owner-only status and controls for an account linked to e-mail statements. */
export function StatementPanel({ accountId, status, result, onChanged }: {
  accountId: string;
  status: StatementStatus;
  /** Latest explicit link/apply/skip status for this link; null falls back to the newest processed e-mail. */
  result: string | null;
  onChanged: (message: string, result: string | null) => void;
}) {
  const link = status.links.find((l) => l.accountId === accountId);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const context = getStorageContextKey();
  if (!link) return null;
  const messages = status.messages.filter((m) => m.broker === link.broker || m.broker === null).slice(0, 8);
  const blocked = (result ?? status.messages.find((m) => m.broker === link.broker)?.status) === 'out-of-order';
  const run = (action: string, done: (value: never) => string) => {
    setBusy(true);
    setError('');
    void holdingsContextApi<never>(context, action, { accountId })
      .then(async (value) => {
        await holdingsStore().reload();
        if (context !== getStorageContextKey()) return;
        const nextResult = action === 'holdings.statement.unlink' ? null : String((value as { status?: unknown } | null)?.status ?? '') || null;
        onChanged(done(value), nextResult);
      })
      .catch((reason: unknown) => {
        if (context === getStorageContextKey()) setError(reason instanceof Error ? reason.message : '對帳單同步暫時無法使用。');
      })
      .finally(() => setBusy(false));
  };
  return (
    <section className="console-card" aria-label="Email 對帳單同步">
      <h3>Email 對帳單同步 · {brokerName(link.broker)} {marketLabel(link.market)}</h3>
      <p className="holdings-muted">
        {link.broker === 'sinopac'
          ? '每天由 Gmail 自動送出券商 PDF 對帳單：成交加減到這個帳戶，報告附的庫存會把股數校正成券商的數字（含配股），不在庫存裡的股票會移除。'
          : '每天由 Gmail 自動送出券商 PDF 對帳單，讀到的買賣會加減到這個帳戶；配股、分割等請用「修正持股」調整。'}
      </p>
      <p role="status">{link.pending ? `${link.pending} 筆成交待套用` : '沒有待套用的成交'}</p>
      {error && <p role="alert">{error}</p>}
      {messages.length > 0 ? (
        <ul className="holdings-statement-log" aria-label="最近處理的對帳單">
          {messages.map((m, index) => (
            <li key={index}>
              <span>{m.reportDate?.replaceAll('-', '/') ?? (m.receivedAt ? formatDateTime(m.receivedAt, false) : '—')}</span>
              <span>{label(m.status)}</span>
              {m.trades > 0 && <span>{m.trades} 筆</span>}
            </li>
          ))}
        </ul>
      ) : (
        <p className="holdings-muted">尚未收到對帳單。</p>
      )}
      <div className="holdings-toolbar">
        <button type="button" className="primary-button" disabled={busy}
          onClick={() => run('holdings.statement.apply', (value: ApplyResult) => applyText(value))}>
          {busy ? '處理中…' : '立即套用'}
        </button>
        {blocked && (
          <button type="button" className="text-button" disabled={busy}
            onClick={() => {
              if (confirm('略過後，此帳戶目前所有待處理的對帳單資料（含晚到的）都不會套用到持股，之後收到的對帳單照常套用。' +
                '略過後請用「修正持股」把股數與平均成本改成券商最新對帳單的數字。確定略過？'))
                run('holdings.statement.skip', (value: ApplyResult) => applyText(value));
            }}>
            略過晚到資料
          </button>
        )}
        <button type="button" className="text-button" disabled={busy}
          onClick={() => {
            if (confirm('取消連結後不再自動更新此帳戶，持股會保留。確定取消？'))
              run('holdings.statement.unlink', () => '已取消對帳單連結，持股保留。');
          }}>
          取消連結
        </button>
      </div>
    </section>
  );
}
