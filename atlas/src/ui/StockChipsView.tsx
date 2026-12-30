import { useState } from 'react';
import { formatCount, isChipsPageSymbol } from '../report/twChips';
import { ChipsReport, useStockChips } from './financials/ChipsCard';
import { InsiderBuysCard } from './financials/InsiderBuysCard';
import { InstitutionPanel } from './research/InstitutionPanel';
import { StockSubTabs } from './StockTabs';

/** 籌碼: who holds and trades this stock. Taiwan has institutions and shareholders; US filings give insider purchases. */
export default function StockChipsView({ symbol }: { symbol: string }) {
  if (!isChipsPageSymbol(symbol)) return <InsiderBuysCard symbol={symbol} />;
  // Funds have institutional trades but no tracked shareholder count.
  if (symbol.startsWith('00')) return <InstitutionPanel symbol={symbol} />;
  return <TaiwanChips symbol={symbol} />;
}

function TaiwanChips({ symbol }: { symbol: string }) {
  const [part, setPart] = useState<'institutions' | 'holders'>('institutions');
  const report = useStockChips(symbol);
  const { chips } = report;
  return <>
    <StockSubTabs label="籌碼項目" testId="chips-part" active={part} onSelect={setPart} items={[
      { id: 'institutions', label: '法人', value: chips?.foreign ? `外資 ${chips.foreign.pct.toFixed(1)}%` : '—' },
      { id: 'holders', label: '股東', value: chips?.holders ? `${formatCount(chips.holders.count)} 人` : '—' },
    ]} />
    <div className="fin-chips-section" aria-busy={report.result === null}>
      {part === 'institutions' ? <><ChipsReport symbol={symbol} card="foreign" {...report} /><InstitutionPanel symbol={symbol} /></>
        : <ChipsReport symbol={symbol} card="holders" {...report} />}
    </div>
  </>;
}
