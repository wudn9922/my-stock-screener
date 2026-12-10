import { useEffect, useState } from 'react';
import { companyBrief, companyIndustry } from '../../fundamentals/companyOverview';
import { loadUniverse, type UniverseMarketKey } from '../../report/universe';

/** Mounted independently of financial history (which may be pending or unavailable). */
export function CompanyOverview({ symbol, market }: { symbol: string; market: UniverseMarketKey }) {
  const brief = companyBrief(symbol);
  const [observed, setObserved] = useState<{
    symbol: string;
    industry: ReturnType<typeof companyIndustry>;
  } | null>(null);
  useEffect(() => {
    let active = true;
    void loadUniverse().then((result) => {
      if (!active) return;
      setObserved({ symbol, industry: result.status === 'ok' ? companyIndustry(result.universe, symbol, market) : null });
    });
    return () => { active = false; };
  }, [symbol, market]);
  const industry = observed?.symbol === symbol ? observed.industry : null;
  if (!brief && !industry) return null;

  return (
    <section className="fin-company-overview" aria-label="公司概況">
      <h2>公司概況</h2>
      {industry && <p className="fin-company-industry">
        <strong>{industry.sectorOnly ? '產業大類' : '產業'}：</strong>
        {industry.value}<small>（{industry.source}）</small>
      </p>}
      {brief ? <>
        <p className="fin-company-industry">
          <strong>主要業務：</strong>{brief.category}
        </p>
        <p>{brief.summary}</p>
        <a href={brief.source.href} target="_blank" rel="noreferrer">{brief.source.label} ↗</a>
      </> : <p className="muted">目前沒有已核對來源的公司簡介。</p>}
    </section>
  );
}
