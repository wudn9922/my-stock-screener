import type { ReactNode } from 'react';
import './stockTabs.css';

/** Views of the chart page; 財務 is its own page. 價量, 相對大盤 (`research`) and 公告 share the 分析 tab. */
export type StockView = 'chart' | 'chips' | 'volume' | 'research' | 'notices';
export type StockTab = 'chart' | 'financials' | 'chips' | 'analysis';

const LABELS: Record<StockTab, string> = { chart: 'K線', financials: '財務', chips: '籌碼', analysis: '分析' };
export const stockTabOf = (view: StockView): StockTab => (view === 'chart' || view === 'chips' ? view : 'analysis');

export const ANALYSIS_VIEWS = [
  { id: 'volume', label: '價量' },
  { id: 'research', label: '相對大盤' },
  { id: 'notices', label: '公告' },
] as const satisfies readonly { id: StockView; label: string }[];

/**
 * 「K線｜財務｜籌碼｜分析」 switch for one stock. Shared by the chart header and the financials header. The tab
 * the user is on is marked with aria-current; another tab asks the host to switch (keeping the symbol).
 * Hosts without the chart views pass only `['chart', 'financials']`.
 * Optional analysis triggers share the same frame without changing the active page.
 */
export function StockTabs({ active, onSelect, className, children, tabs = ['chart', 'financials', 'chips', 'analysis'] }: {
  active: StockTab;
  onSelect: (view: StockView | 'financials') => void;
  className?: string;
  tabs?: readonly StockTab[];
  children?: ReactNode;
}) {
  return (
    <nav className={`stock-tabs${className ? ` ${className}` : ''}`} aria-label="個股頁面">
      {tabs.map((tab) => {
        const current = tab === active;
        return (
          <button
            key={tab}
            type="button"
            className={current ? 'active' : ''}
            aria-current={current ? 'page' : undefined}
            data-testid={`stock-tab-${tab}`}
            onClick={() => {
              if (!current) onSelect(tab === 'analysis' ? 'volume' : tab);
            }}
          >
            {LABELS[tab]}
          </button>
        );
      })}
      {children}
    </nav>
  );
}

/** Second row under the stock tabs, the same in 財務, 籌碼 and 分析. `value` adds the headline figure of an item. */
export function StockSubTabs<Id extends string>({ label, items, active, onSelect, testId = 'stock-tab' }: {
  label: string;
  items: readonly { id: Id; label: string; value?: string }[];
  active: Id;
  onSelect: (id: Id) => void;
  testId?: string;
}) {
  return (
    <nav className="stock-subtabs" aria-label={label}>
      {items.map(({ id, label: text, value }) => (
        <button key={id} type="button" className={id === active ? 'active' : ''} aria-current={id === active ? 'page' : undefined}
          data-testid={`${testId}-${id}`} onClick={() => { if (id !== active) onSelect(id); }}>
          <span>{text}</span>
          {value !== undefined && <b>{value}</b>}
        </button>
      ))}
    </nav>
  );
}
