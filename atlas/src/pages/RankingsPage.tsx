import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { chartList } from '../app/listContext';
import { rankForeign, loadForeignRanking, type ForeignDirection, type ForeignHorizon, type ForeignRankingResult, type ForeignUnit } from '../report/foreignRanking';
import { rankInsiders, type InsiderList, type InsiderRow } from '../report/insiderRanking';
import { monthDay, sparkline } from '../report/twChips';
import type { GroupItem } from '../report/schema';
import { loadUniverse, UNIVERSE_GROUP_KEYS, type UniverseMarket } from '../report/universe';
import { compactAxisCount, displayTicker, formatPercent, stockDisplayName, toneClass } from '../ui/format';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { PageState } from '../ui/PageState';
import { useInsiderBuys } from '../ui/useInsiderBuys';
import type { PageProps } from './pageProps';
import '../ui/rankings.css';

const FIRST_ROWS = 30;
const MAX_ROWS = 100;

/** 市場 › 排行: whose holdings of Taiwan stocks foreign investors changed most, and US stocks their own insiders bought. */
export default function RankingsPage({ market, navigate, openChart }: PageProps & { market?: 'us' }) {
  const [attempt, setAttempt] = useState(0);
  const universe = useUniverseMarket(market === 'us' ? 'US' : 'TW', attempt);
  const shared = { universe, attempt, retry: () => setAttempt(value => value + 1), openChart };
  return (
    <div className="page rankings-page">
      <div className="rankings-bar">
        <Segments label="排行種類" className="rankings-tabs" value={market ?? 'tw'} options={[['tw', '台股外資'], ['us', '美股內部人']]}
          onChange={value => navigate(value === 'us' ? { page: 'rankings', market: 'us' } : { page: 'rankings' })} />
      </div>
      {/* Both stay mounted once opened, so each keeps its choices. */}
      <div hidden={market === 'us'}><ForeignRanking {...shared} active={market !== 'us'} /></div>
      <div hidden={market !== 'us'}><InsiderRanking {...shared} active={market === 'us'}
        screen={() => navigate({ page: 'screener', market: 'us', group: UNIVERSE_GROUP_KEYS.US, f: 'ib:2' })} /></div>
    </div>
  );
}

type MarketItems = { market: 'TW' | 'US'; attempt: number; data: UniverseMarket | null };
function useUniverseMarket(market: 'TW' | 'US', attempt: number): MarketItems | undefined {
  const [loaded, setLoaded] = useState<MarketItems>();
  useEffect(() => {
    let live = true;
    void loadUniverse().then(result => {
      if (live) setLoaded({ market, attempt, data: result.status === 'ok' ? result.universe.markets[market] ?? null : null });
    });
    return () => { live = false; };
  }, [market, attempt]);
  return loaded?.market === market && loaded.attempt === attempt ? loaded : undefined;
}

interface ListProps extends Pick<PageProps, 'openChart'> {
  universe: MarketItems | undefined;
  attempt: number;
  retry: () => void;
  active: boolean;
}

function Segments<T extends string | number>({ label, value, options, onChange, className = '' }: {
  label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (value: T) => void; className?: string;
}) {
  return <div className={`segmented compact ${className}`} role="group" aria-label={label}>
    {options.map(([option, text]) => <button key={option} type="button" className={option === value ? 'active' : ''}
      aria-pressed={option === value} onClick={() => option === value || onChange(option)}>{text}</button>)}
  </div>;
}

/** The first 30 rows, the rest of the top 100 on request; `id` starts a new list at 30 again. */
function RankedList<Row extends { symbol: string; name: string }>({ id, name, className, head, rows, render, openChart, empty }: {
  id: string; name: string; className: string; head: ReactNode; rows: readonly Row[]; render: (row: Row) => ReactNode;
  openChart: PageProps['openChart']; empty: string;
}) {
  const [expanded, setExpanded] = useState('');
  const top = rows.slice(0, MAX_ROWS);
  if (!top.length) return <PageState kind="empty" title={empty} />;
  const shown = expanded === id ? top : top.slice(0, FIRST_ROWS);
  return <>
    <div className={`card rankings-list ${className}`}>
      <div className="rankings-head" aria-hidden="true">{head}</div>
      <ol className="rankings-list" aria-label={name}>
        {shown.map((row, index) => <li key={row.symbol}>
          <button type="button" className="rankings-row"
            onClick={() => openChart({ symbol: row.symbol, name: row.name, list: chartList(name, top) })}>
            <span className="rk-rank">{index + 1}</span>
            {render(row)}
          </button>
        </li>)}
      </ol>
    </div>
    {shown.length < top.length && <div className="rankings-more">
      <button type="button" className="ghost-button" onClick={() => setExpanded(id)}>看前 {top.length} 名</button>
    </div>}
  </>;
}

const HORIZON_LABELS = [[5, '近 1 週'], [21, '近 1 個月'], [63, '近 3 個月']] as const satisfies readonly (readonly [ForeignHorizon, string])[];

const money = (value: number) => value >= 1e12 ? `${(value / 1e12).toFixed(2)}兆` : compactAxisCount(value);

function ForeignRanking({ universe, attempt, retry, active, openChart }: ListProps) {
  const [loaded, setLoaded] = useState<{ attempt: number; result: ForeignRankingResult }>();
  const [direction, setDirection] = useState<ForeignDirection>('buy');
  const [horizon, setHorizon] = useState<ForeignHorizon>(21);
  const [unit, setUnit] = useState<ForeignUnit>('points');
  useEffect(() => {
    if (!active || loaded?.attempt === attempt) return;
    let live = true;
    void loadForeignRanking().then(result => { if (live) setLoaded({ attempt, result }); });
    return () => { live = false; };
  }, [active, attempt, loaded]);
  const items = active && universe?.market === 'TW' ? universe.data?.items : undefined;
  const file = loaded?.result.status === 'ok' ? loaded.result.file : null;
  const rows = useMemo(() => file && items ? rankForeign(file, items, { direction, horizon, unit }) : null,
    [file, items, direction, horizon, unit]);

  if (!active) return null;
  if (loaded?.attempt !== attempt || !universe) return <PageState kind="loading" title="載入外資排行…" />;
  if (loaded.result.status === 'missing') return <PageState kind="empty" title="外資排行尚未產生" message="下次網站更新後就會出現。" onRetry={retry} />;
  if (!file || !rows) return <PageState kind="error" title="外資排行暫時無法取得" onRetry={retry} />;

  const { twse, tpex } = file.days;
  const at = HORIZON_LABELS.findIndex(([sessions]) => sessions === horizon);
  const verb = direction === 'buy' ? '增加' : '減少';
  const sign = (value: number) => value > 0 ? '+' : value < 0 ? '-' : '';
  const asPoints = (row: { points: number }) => `${sign(row.points)}${Math.abs(row.points).toFixed(2)} 點`;
  const asValue = (row: { value: number | null }) => row.value === null ? '—' : `${sign(row.value)}${money(Math.abs(row.value))}`;
  return <>
    <div className="rankings-bar rankings-controls">
      <Segments label="方向" value={direction} onChange={setDirection} options={[['buy', '加碼'], ['sell', '減碼']]} />
      <Segments label="期間" value={horizon} onChange={setHorizon} options={HORIZON_LABELS} />
      <Segments label="排序依據" value={unit} onChange={setUnit} options={[['points', '持股比率'], ['value', '金額']]} />
    </div>
    <div className="rankings-meta">
      <p>{twse.asOf === tpex.asOf ? `資料到 ${monthDay(twse.asOf)}` : `資料到 上市 ${monthDay(twse.asOf)}、上櫃 ${monthDay(tpex.asOf)}`}
        {twse.from[at] && `，從 ${monthDay(twse.from[at])} 算起`}</p>
      <HelpDisclosure label="怎麼排的">
        <p>外資持股占公司股數的比率，這段期間增減多少。從 28% 變 30%，就是 +2 點。</p>
        <p>金額是用現在的市值換算的約略值，不是外資實際花的錢。</p>
        <p>只排 20 日平均成交金額 2,000 萬元以上的股票。部分上櫃股還沒有 3 個月的資料。</p>
        <p>增資、換股會讓比率單日大跳，那幾天改用外資當天的買賣超算。</p>
        <p>這是外資已經買賣的結果，不是買進建議。</p>
      </HelpDisclosure>
    </div>
    <RankedList id={`${direction}:${horizon}:${unit}`} name={`外資${direction === 'buy' ? '加碼' : '減碼'}排行`} className="rankings-foreign" rows={rows}
      openChart={openChart} empty="這段期間沒有符合的股票"
      head={<><span className="rk-rank">名次</span><span className="rk-name">股票</span><span className="rk-trend">近 3 個月外資持股</span>
        <span className="rk-second">現在持股</span><span className="rk-note">{verb}天數</span><span className="rk-price">同期股價</span>
        <span className="rk-main">{unit === 'points' ? '持股變化' : '約當金額'}</span></>}
      render={row => <>
        <span className="rk-name"><b>{row.name}</b><small>{displayTicker(row.symbol)}</small></span>
        <Trend values={row.trend} />
        <span className="rk-second" data-label="持股">{row.pct.toFixed(1)}%</span>
        <span className="rk-note">{horizon} 日中 {row.sessions} 日{verb}</span>
        <span className="rk-price" data-label="股價"><b className={toneClass(row.priceChange, 1)}>{formatPercent(row.priceChange, 1)}</b></span>
        <span className={`rk-main ${toneClass(row.points)}`}>{unit === 'points' ? asPoints(row) : asValue(row)}</span>
      </>} />
  </>;
}

function Trend({ values }: { values: readonly (number | null)[] }) {
  const line = sparkline(values, 72, 26, 3);
  return <span className="rk-trend" aria-hidden="true">{line && <svg viewBox="0 0 72 26" preserveAspectRatio="none">
    <path d={line.d} vectorEffect="non-scaling-stroke" />
  </svg>}</span>;
}

const INSIDER_LISTS = [['people', '最多人買'], ['amount', '買最多錢'], ['holders', '大股東']] as const satisfies readonly (readonly [InsiderList, string])[];
const NO_ITEMS: readonly GroupItem[] = [];

function InsiderRanking({ universe, attempt, retry, active, openChart, screen }: ListProps & { screen: () => void }) {
  const [list, setList] = useState<InsiderList>('people');
  const [opened, setOpened] = useState(active);
  if (active && !opened) setOpened(true);
  const file = useInsiderBuys(opened, attempt);
  const items = active && universe?.market === 'US' ? universe.data?.items : undefined;
  const { rows, implausible } = useMemo(() => file ? rankInsiders(file, items ?? NO_ITEMS, list) : { rows: [], implausible: 0 }, [file, items, list]);

  if (!active) return null;
  if (file === undefined || !universe) return <PageState kind="loading" title="載入內部人排行…" />;
  if (!file || !items) return <PageState kind="error" title="內部人排行暫時無法取得" onRetry={retry} />;

  const people = list === 'people';
  const count = (row: InsiderRow) => `${row.count} ${list === 'holders' ? '家' : '人'}`;
  const amount = (row: InsiderRow) => `${compactAxisCount(row.amount)}美元`;
  const share = (row: InsiderRow) => row.share === null ? '—' : row.share < 0.0001 ? '<0.01%' : `${(row.share * 100).toFixed(2)}%`;
  return <>
    <div className="rankings-bar rankings-controls">
      <Segments label="排行方式" value={list} onChange={setList} options={INSIDER_LISTS} />
    </div>
    <div className="rankings-meta">
      <p>近 90 天在市場上買進，資料到 {monthDay(file.asOf)}{file.filterCoverage?.status === 'blocked' && '；部分申報還沒補齊，排行可能不完整'}{list !== 'holders' && '。人數多、金額大，不代表之後比較會漲'}</p>
      <HelpDisclosure label="怎麼排的">
        <p>{list === 'holders' ? '持股超過一成的股東，還有派人當董事的基金，買進的總金額。'
          : '公司的董事和主管自己掏錢買自家股票；照預定計畫自動買的不算。'}每人至少 2.5 萬美元才算。</p>
        <p>「30 天集體」是 30 天內至少三組人各自買進。</p>
        <p>只排 20 日平均成交金額 100 萬美元以上的股票。申報還沒確認完的公司不列{implausible > 0 && `；有 ${implausible} 家金額超過公司市值一半，多半是申報填錯，也不列`}。</p>
        {list !== 'holders' && <p>回測 2011 到 2026 年：市值 20 億美元以下的公司，有一人買就有小幅加分，股價已經在漲的比較明顯；更多人、更多錢沒有更好。更大的公司不論漲跌都看不出幫助。</p>}
        <p>資料來自 SEC Form 4，只有買進，沒有賣出。</p>
      </HelpDisclosure>
    </div>
    <RankedList id={list} name={`美股內部人${INSIDER_LISTS.find(([key]) => key === list)![1]}`} className="rankings-insider" rows={rows}
      openChart={openChart} empty="目前沒有符合的股票"
      head={<><span className="rk-rank">名次</span><span className="rk-name">股票</span><span className="rk-note">誰買的</span>
        <span className="rk-date">最後買進</span><span className="rk-share">占市值</span><span className="rk-price">近月股價</span>
        <span className="rk-second">{people ? '金額' : list === 'holders' ? '家數' : '人數'}</span><span className="rk-main">{people ? '人數' : '金額'}</span></>}
      render={row => <>
        <span className="rk-name"><b>{displayTicker(row.symbol)}</b><small>{stockDisplayName(row.symbol, row.name)}</small>
          {row.cluster && <span className="rk-tag">30 天集體</span>}</span>
        <span className="rk-note" title={row.who.join('、')}>{row.who.join('、')}</span>
        <span className="rk-date" data-label="最後買進">{monthDay(row.lastDate)}</span>
        <span className="rk-share" data-wide>{share(row)}</span>
        <span className="rk-price" data-label="近月股價"><b className={toneClass(row.priceChange, 1)}>{formatPercent(row.priceChange, 1)}</b></span>
        <span className="rk-second">{people ? amount(row) : count(row)}</span>
        <span className="rk-main">{people ? count(row) : amount(row)}</span>
      </>} />
    {list !== 'holders' && <div className="rankings-more"><button type="button" className="text-button rankings-screen" onClick={screen}>
      用「董事或主管買進」去選股</button></div>}
  </>;
}
