import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { BarChart3, Layers3, SlidersHorizontal, Users, X } from 'lucide-react';
import { createPortal } from 'react-dom';
import { useDialogFocus } from './useDialogFocus';
import { marketVolumeValue } from './format';
import {
  EMPTY_FILTERS, activeChips, amountThresholdOf, needsGrowth, peRangeOf, peRiverRangeOf,
  removeFilter, volumeThresholdOf, type ChipId, type FilterState,
} from '../pages/screenerFilters';
import { TechnicalSections } from './filterSheet/TechnicalSections';
import { ChipSections } from './filterSheet/ChipSections';
import { FundamentalSections } from './filterSheet/FundamentalSections';
import { GrowthSection } from './filterSheet/GrowthSection';
import { termsOf, type GateTermsMap } from './filterSheet/GrowthGateBlock';
import type { FilterSheetProps, TermEdits, TermEditor } from './filterSheet/types';
import './filter-sheet.css';

export type { FilterSheetProps } from './filterSheet/types';

const DIALOG_ID = 'screener-filters';

export function FilterSheet(props: FilterSheetProps) {
  const { open, market, value, availability, growth, growthLoading, onNeedGrowth, onClose } = props;
  const [draft, setDraft] = useState<FilterState>(value);
  const [volumeText, setVolumeText] = useState(value.vol === null ? '' : String(marketVolumeValue(value.vol, market)));
  const [amountText, setAmountText] = useState(value.amt == null ? '' : String(value.amt / 1_000_000));
  const [peLower, setPeLower] = useState(String(value.pe?.min ?? ''));
  const [peUpper, setPeUpper] = useState(String(value.pe?.max ?? ''));
  const [perLower, setPerLower] = useState(String(value.per?.min ?? ''));
  const [perUpper, setPerUpper] = useState(String(value.per?.max ?? ''));
  const [monthlyCount, setMonthlyCount] = useState(value.mrev?.months ?? 3);
  const [terms, setTerms] = useState<GateTermsMap>(() => termsOf(value));
  const [termEdits, setTermEdits] = useState<TermEdits>({});
  const [category, setCategory] = useState<'all' | 'technical' | 'chips' | 'fundamental'>('all');
  const sheetRef = useRef<HTMLDivElement>(null);
  const backdropRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; y: number; dy: number } | null>(null);
  // Each opening starts from the applied conditions.
  useEffect(() => {
    if (!open) return;
    setDraft(value);
    setVolumeText(value.vol === null ? '' : String(marketVolumeValue(value.vol, market)));
    setAmountText(value.amt == null ? '' : String(value.amt / 1_000_000));
    setPeLower(String(value.pe?.min ?? ''));
    setPeUpper(String(value.pe?.max ?? ''));
    setPerLower(String(value.per?.min ?? ''));
    setPerUpper(String(value.per?.max ?? ''));
    setTerms(termsOf(value));
    setTermEdits({});
    setMonthlyCount(value.mrev?.months ?? 3);
  }, [open]);
  useDialogFocus(open, DIALOG_ID);
  useEffect(() => {
    if (!open) return;
    const viewport = window.visualViewport;
    const resize = () => {
      const backdrop = backdropRef.current;
      if (!backdrop) return;
      const height = viewport?.height ?? window.innerHeight;
      backdrop.style.height = `${height}px`;
      backdrop.classList.toggle('fs-short', height <= 360);
      backdrop.style.top = `${viewport?.offsetTop ?? 0}px`;
      backdrop.style.bottom = 'auto';
    };
    resize();
    viewport?.addEventListener('resize', resize);
    viewport?.addEventListener('scroll', resize);
    window.addEventListener('resize', resize);
    return () => { viewport?.removeEventListener('resize', resize); viewport?.removeEventListener('scroll', resize); window.removeEventListener('resize', resize); };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  }, [open, onClose]);
  const wantsGrowth = needsGrowth(draft);
  // The growth data is small; load it as soon as the sheet opens so the coverage notes can show real counts.
  useEffect(() => {
    if (open) onNeedGrowth();
  }, [open, onNeedGrowth]);
  const volumeInvalid = volumeThresholdOf(volumeText, market) === undefined;
  const amountInvalid = amountThresholdOf(amountText) === undefined;
  const peInvalid = peRangeOf(peLower, peUpper) === undefined;
  const perInvalid = peRiverRangeOf(perLower, perUpper) === undefined;
  // The last valid number stays in draft while typing, but must not stand in for an invalid edit.
  const invalidDraft = volumeInvalid || amountInvalid || peInvalid || perInvalid
    || Object.values(termEdits).some((group) => Object.values(group).some(({ invalid }) => invalid));
  const count = useMemo(() => (open && !invalidDraft ? props.countFor(draft) : null), [open, invalidDraft, draft, props.countFor]);
  if (!open) return null;

  const valuationDraftStatus = props.valuationStatusFor(draft);
  const update = (patch: Partial<FilterState>) => setDraft((previous) => ({ ...previous, ...patch }));
  const termEditor = (scope: string, field = 'min'): TermEditor => ({
    value: termEdits[scope]?.[field],
    change: (edit) => setTermEdits((previous) => ({ ...previous, [scope]: { ...previous[scope], [field]: edit } })),
    clear: () => setTermEdits((previous) => {
      const group = { ...previous[scope] };
      delete group[field];
      return { ...previous, [scope]: group };
    }),
  });
  const removeDraftFilter = (id: ChipId) => {
    const next = removeFilter(draft, id);
    const extras = draft.extraGates ?? [];
    setDraft(next);
    setTermEdits((previous) => {
      // Extra rules are renumbered after a removal. Move drafts with their rules, or to the primary
      // slot on promotion; otherwise removing a different rule could silently discard an invalid edit.
      const remaining = Object.fromEntries(Object.entries(previous).filter(([scope]) => scope !== id && !scope.startsWith('growth:')));
      (next.extraGates ?? []).forEach((entry, index) => {
        const edited = previous[`growth:${extras.indexOf(entry)}`];
        if (edited) remaining[`growth:${index}`] = edited;
      });
      if (id === 'eps' || id === 'rev' || id === 'epsY' || id === 'revY') {
        const promoted = previous[`growth:${extras.findIndex(({ kind }) => kind === id)}`];
        if (promoted) remaining[id] = promoted;
      }
      return remaining;
    });
    return next;
  };

  // Drag the handle down to dismiss; the pointer moves only touch the transform.
  const onHandleDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    drag.current = { id: event.pointerId, y: event.clientY, dy: 0 };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (sheetRef.current) sheetRef.current.style.transition = 'none';
  };
  const onHandleMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const state = drag.current;
    if (!state || state.id !== event.pointerId || !sheetRef.current) return;
    state.dy = Math.max(0, event.clientY - state.y);
    sheetRef.current.style.transform = `translateY(${state.dy}px)`;
  };
  const onHandleUp = () => {
    const state = drag.current;
    drag.current = null;
    if (!state || !sheetRef.current) return;
    sheetRef.current.style.transition = '';
    if (state.dy > 90) onClose();
    else sheetRef.current.style.transform = '';
  };

  const growthPending = growth === undefined || growthLoading;
  // Nothing at all to filter on (data missing, or none of the rows has any): one explanation for the whole block.
  const fundamentalsBlocked =
    !growthPending && availability.eps && availability.rev && availability.epsY && availability.revY && availability.accel && availability.accelY
      ? availability.eps
      : null;
  const marketName = market === 'US' ? '美股' : '台股';
  const draftChips = activeChips(draft, availability, market, props.hasFixedMAs);
  const fundamentalCount = draftChips.filter((chip) => ['pe', 'per', 'eps', 'epsY', 'rev', 'revY', 'epss', 'accel', 'accelY', 'fq', 'fqeps', 'mrev', 'mrev3'].includes(chip.key)).length;
  const chipCount = draftChips.filter((chip) => chip.key === 'insider').length;
  const section = { market, availability, draft, update, termEditor };

  return createPortal(
    <div className="fs-backdrop" ref={backdropRef} onClick={onClose}>
      <div
        ref={sheetRef}
        className="fs-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="fs-title"
        data-dialog-focus={DIALOG_ID}
        onClick={(event) => event.stopPropagation()}
      >
        <div
          className="fs-handle"
          aria-hidden="true"
          onPointerDown={onHandleDown}
          onPointerMove={onHandleMove}
          onPointerUp={onHandleUp}
          onPointerCancel={onHandleUp}
        >
          <span />
        </div>
        <header className="fs-head">
          <div>
            <b id="fs-title"><SlidersHorizontal size={19} />篩選條件</b>
            <small>
              {market === 'TW' ? '台股' : '美股'} · {props.groupName}
            </small>
          </div>
          <button type="button" className="icon-button" aria-label="關閉篩選" onClick={onClose}>
            <X size={18} />
          </button>
        </header>
        <div className="fs-content">
        <nav className="fs-categories" aria-label="篩選分類">
          {([
            ['all', '全部條件', Layers3, draftChips.length],
            ['technical', '行情與技術', BarChart3, draftChips.length - fundamentalCount - chipCount],
            // Insider purchases are the only condition here so far, and only US filings are read.
            ...(market === 'US' ? [['chips', '籌碼', Users, chipCount] as const] : []),
            ['fundamental', '基本面', SlidersHorizontal, fundamentalCount],
          ] as const).map(([key, label, Icon, selected]) => <button key={key} type="button" aria-pressed={category === key} onClick={() => setCategory(key)}><Icon size={16} />{label}{selected > 0 && <span>{selected}</span>}</button>)}
        </nav>
        {draftChips.length > 0 && <div className="fs-selection" aria-label="草稿條件">
          <span>{invalidDraft ? '上一次有效條件：' : '已選 '}{draftChips.length} 項<span className="fs-and">全部滿足</span></span>
          <div>{draftChips.map((chip) => <button key={chip.id} type="button" title={chip.unavailable ?? chip.detail} aria-description={chip.unavailable ? undefined : chip.detail} aria-label={`移除${chip.label}`} onClick={() => {
            const next = removeDraftFilter(chip.id);
            if (chip.id === 'vol') setVolumeText('');
            if (chip.id === 'amt') setAmountText('');
            if (chip.id === 'pe') { setPeLower(''); setPeUpper(''); }
            if (chip.id === 'per') { setPerLower(''); setPerUpper(''); }
            setTerms(termsOf(next));
          }}>{chip.label}{chip.unavailable && '（暫不套用）'}<X size={12} /></button>)}</div>
        </div>}
        <div className="fs-body">
          <div hidden={category !== 'all' && category !== 'technical'}>
            <TechnicalSections
              {...section}
              marketName={marketName} setDraft={setDraft} invalidDraft={invalidDraft}
              onPreset={props.onPreset} hasFixedMAs={props.hasFixedMAs} shortHighWindow={props.shortHighWindow} patternsAsOf={props.patternsAsOf}
              volumeText={volumeText} setVolumeText={setVolumeText} volumeInvalid={volumeInvalid}
              amountText={amountText} setAmountText={setAmountText} amountInvalid={amountInvalid}
            />
          </div>
          {market === 'US' && <div hidden={category !== 'all' && category !== 'chips'}>
            <ChipSections {...section} insiderNotice={props.insiderNotice} />
          </div>}
          <div hidden={category !== 'all' && category !== 'fundamental'}>
            <FundamentalSections
              {...section}
              growthPending={growthPending} fundamentalsBlocked={fundamentalsBlocked}
              retryPe={props.retryPe} retryPeRiver={props.retryPeRiver}
              monthlyRevenueNotice={props.monthlyRevenueNotice}
              peLower={peLower} setPeLower={setPeLower} peUpper={peUpper} setPeUpper={setPeUpper} peInvalid={peInvalid}
              perLower={perLower} setPerLower={setPerLower} perUpper={perUpper} setPerUpper={setPerUpper} perInvalid={perInvalid}
              monthlyCount={monthlyCount} setMonthlyCount={setMonthlyCount}
            />
            <GrowthSection
              {...section}
              marketName={marketName} growth={growth} growthLoading={growthLoading} coverage={props.coverage}
              growthPending={growthPending} fundamentalsBlocked={fundamentalsBlocked}
              terms={terms} setTerms={setTerms} removeDraftFilter={removeDraftFilter} draftChips={draftChips}
            />
          </div>
        </div>
        </div>
        <footer className="fs-foot">
          <button type="button" className="ghost-button" onClick={() => { setDraft({ ...EMPTY_FILTERS, tr: [] }); setTerms(termsOf(EMPTY_FILTERS)); setTermEdits({}); setMonthlyCount(3); setVolumeText(''); setAmountText(''); setPeLower(''); setPeUpper(''); setPerLower(''); setPerUpper(''); }}>
            重設
          </button>
          <button type="button" className="primary-button fs-apply" disabled={invalidDraft || valuationDraftStatus !== null} onClick={() => {
            if (!invalidDraft && !valuationDraftStatus) props.onApply(draft);
          }}>
            {invalidDraft ? '套用（請修正條件）' : valuationDraftStatus ? `套用（${valuationDraftStatus}）` : (wantsGrowth && (growth === undefined || growthLoading)) || count === null ? '套用' : `套用（${count.toLocaleString('en-US')} 檔）`}
          </button>
        </footer>
      </div>
    </div>,
    document.fullscreenElement ?? document.body,
  );
}
