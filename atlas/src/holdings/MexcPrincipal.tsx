import { formatDateTime, toneClass } from '../ui/format';
import { formatAmount, Money, decimalText } from './model';
import { formatHoldingPnl } from './displayFormat';
import { sumKnown, type ExchangeMetrics } from './mexcMetrics';
const amount = (v: string | null) => (v === null ? '—' : formatAmount(v) + ' USDT');
export function MexcPrincipal({ metrics: m, spotError }: { metrics: ExchangeMetrics; spotError?: string }) {
  const gain = m.total !== null && m.principal !== null ? decimalText(new Money(m.total).minus(m.principal)) : null;
  return (
    <section aria-label="帳戶本金摘要" className="holdings-principal-summary">
      <dl className="portfolio-total-values">
        <div>
          <dt>本金報酬率</dt>
          <dd className={toneClass(m.percent === null ? null : Number(m.percent))}>
            <strong>{m.percent === null ? '—' : formatHoldingPnl(m.percent) + '%'}</strong>
          </dd>
        </div>
        <div>
          <dt>賺賠</dt>
          <dd className={toneClass(gain === null ? null : Number(gain))}>
            <strong>{gain === null ? '—' : formatHoldingPnl(gain) + ' USDT'}</strong>
          </dd>
        </div>
        <div>
          <dt>帳戶總值</dt>
          <dd>{amount(m.total)}</dd>
        </div>
        <div>
          <dt>本金</dt>
          <dd>{amount(m.principal)}</dd>
        </div>
        <div>
          <dt>現金</dt>
          <dd>{amount(m.cash)}</dd>
        </div>
        <div>
          <dt>已實現損益（合約）</dt>
          <dd>{amount(m.realized)}</dd>
        </div>
      </dl>
      {m.skipped && m.skipped.usdt !== '0' && (
        <p className="holdings-muted">總值已含沒有列在持股的資產，約 {amount(m.skipped.usdt)}。</p>
      )}
      {!!m.skipped?.unpriced && (
        <p className="holdings-muted">有 {m.skipped.unpriced} 種資產在 MEXC 沒有 USDT 報價，未計入總值。</p>
      )}
      {m.pending && (
        <p className="holdings-muted">總值依上次同步的現貨計算；重新同步後，會再加上沒有列在持股的資產。</p>
      )}
      {spotError && <p role="status">現貨同步：{spotError}</p>}
      {m.history?.error && <p role="status">合約歷史：{m.history.error}</p>}
      {m.total === null && <p className="holdings-muted">現貨報價或合約權益尚未完整，不用零補值。</p>}
      <details>
        <summary>計算說明與更新時間</summary>
        <p className="holdings-muted">
          賺賠＝總值－本金；現金＝合約可用餘額＋現貨 USDT；總值＝合約權益＋全部現貨市值。合約損益已反映在權益，不另加總。
        </p>
        <p className="holdings-muted">
          現貨 {m.spotAt ? formatDateTime(m.spotAt) : '未同步'} · 合約{' '}
          {m.futuresAt ? formatDateTime(m.futuresAt) : '未同步'}。
        </p>
        {m.history?.syncedAt && (
          <p className="holdings-muted">
            已實現損益採交易所可取得並已同步的合約紀錄；截至 {formatDateTime(m.history.syncedAt)}
            {!m.history.complete ? '（歷史尚未讀完，或未能核對未平倉部位的已實現損益）' : ''}。
          </p>
        )}
      </details>
    </section>
  );
}
export function MexcGroupPrincipal({ accounts }: { accounts: ExchangeMetrics[] }) {
  const principal = sumKnown(accounts.map((a) => a.principal)),
    total = sumKnown(accounts.map((a) => a.total));
  const percent =
    principal !== null && total !== null && new Money(principal).gt(0)
      ? decimalText(new Money(total).minus(principal).div(principal).times(100))
      : null;
  return (
    <div aria-label="MEXC 本金小計">
      <p>
        MEXC 本金合計 {amount(principal)} · 帳戶總值 {amount(total)} · 本金報酬率{' '}
        {percent === null ? '—' : formatAmount(percent) + '%'}
      </p>
    </div>
  );
}
