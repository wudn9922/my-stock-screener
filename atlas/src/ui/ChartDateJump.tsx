import { CalendarDays } from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import type { DateJumpResult } from '../chart/ChartDateJump';
import { ConsoleDialog } from './ConsoleDialog';
import './chartDateJump.css';

function outcome(result: DateJumpResult | null, requested: string): string {
  switch (result?.status) {
    case 'ok': {
      if (result.period) return `已定位至 ${requested} 所在的${result.period === '1W' ? '週' : '月'} K（${result.date} 起）`;
      return result.date === requested ? `已定位至 ${result.date}` : `${requested} 沒有已載入的 K 線，已定位至前一個可用日期 ${result.date}`;
    }
    case 'outside': return `日期超出已載入的 K 線範圍（${result.first} 至 ${result.last}）。`;
    case 'invalid': return '請輸入有效日期。';
    case 'busy': return '請先結束圖表上的操作再試一次。';
    case 'unavailable': return '目前沒有可定位的 K 線。';
    default: return '';
  }
}

export function ChartDateJump({ enabled, onJump, onLocated }: {
  enabled: boolean; onJump: (date: string) => DateJumpResult; onLocated: (message: string) => void;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState('');
  const [result, setResult] = useState<DateJumpResult | null>(null);
  useLayoutEffect(() => {
    if (!open && restoreFocus.current) {
      trigger.current?.focus({ preventScroll: true });
      restoreFocus.current = false;
    }
  }, [open]);
  function close() {
    restoreFocus.current = true;
    setOpen(false);
    setResult(null);
  }
  return <>
    <button ref={trigger} type="button" className="icon-button chart-date-jump-trigger" aria-label="跳到日期"
      aria-haspopup="dialog" aria-expanded={open} title="跳到日期" disabled={!enabled} onClick={() => setOpen(true)}>
      <CalendarDays aria-hidden="true" size={17} />
    </button>
    {open && <ConsoleDialog title="跳到日期" onClose={close}>
      <form className="chart-date-jump-form" noValidate onSubmit={event => {
        event.preventDefault();
        const target = onJump(date);
        if (target.status !== 'ok') {
          setResult(target);
          return;
        }
        close();
        onLocated(outcome(target, date));
      }}>
        <p>只定位目前週期已載入的 K 線。範圍內沒有該日期的 K 線時，定位至前一個可用日期。</p>
        <label>圖表日期
          <input type="date" value={date} onChange={event => { setDate(event.currentTarget.value); setResult(null); }} />
        </label>
        <p role="status">{outcome(result, date)}</p>
        <div className="chart-date-jump-actions">
          <button type="submit" className="ghost-button">前往日期</button>
          <button type="button" className="ghost-button" onClick={close}>回圖表</button>
        </div>
      </form>
    </ConsoleDialog>}
  </>;
}
