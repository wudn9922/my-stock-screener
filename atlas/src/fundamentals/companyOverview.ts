import type { Universe, UniverseMarketKey } from '../report/universe';
import { industryName } from '../pages/industryNames';

interface CompanyBrief {
  /** Readable business category, not an exchange taxonomy. */
  category: string;
  summary: string;
  source: { label: string; href: string };
}

/** Original, short paraphrases of first-party disclosures, checked 2026-12-09.
 *  Add only issuer-matched facts with a primary source; don't infer business from a ticker or industry.
 */
const taiwanSemiconductor: CompanyBrief = {
  category: '半導體／晶圓代工',
  summary: '替其他公司製造它們設計的晶片，並提供先進封裝服務。製造的晶片用於手機、高效能運算和汽車等產品。',
  source: { label: '台積電 2025 年報', href: 'https://investor.tsmc.com/static/annualReports/2025/chinese/index.html' },
};

const briefs: Readonly<Record<string, CompanyBrief>> = {
  '2330.TW': taiwanSemiconductor,
  TSM: taiwanSemiconductor, // Same issuer's US-listed ADR.
  '2454.TW': {
    category: '半導體／IC 設計',
    summary: '設計整合多種功能的晶片，供手機、智慧電視、網路連線裝置及物聯網產品使用。',
    source: { label: '聯發科公司介紹', href: 'https://www.mediatek.com/company/discover' },
  },
  '2308.TW': {
    category: '電源管理與工業自動化',
    summary: '提供電源供應、散熱與電子零組件，也做工業自動化、電動車動力系統及資料中心基礎設施。',
    source: { label: '台達事業範疇', href: 'https://www.deltaww.com/zh-TW/company/our-businesses' },
  },
  '6488.TWO': {
    category: '半導體／矽晶圓材料',
    summary: '製造並銷售拋光、磊晶等矽晶圓，供晶片製造商用作製作半導體元件的基板。',
    source: { label: '環球晶圓公司簡介', href: 'https://www.sas-globalwafers.com/profile-tw/' },
  },
  AAPL: {
    category: '消費電子與數位服務',
    summary: '設計和銷售 iPhone、Mac、iPad 及穿戴裝置，也經營 App Store、雲端儲存與訂閱等服務。',
    source: { label: 'Apple 年報（Form 10-K）', href: 'https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm' },
  },
  NVDA: {
    category: '半導體／加速運算',
    summary: '設計 GPU 和加速運算平台，產品用於 AI 資料中心與遊戲，也提供連接設備和配套軟體。',
    source: { label: 'NVIDIA 公司簡介（PDF）', href: 'https://www.nvidia.com/content/dam/en-zz/Solutions/about-nvidia/corporate-nvidia-in-brief.pdf' },
  },
  MSFT: {
    category: '軟體與雲端服務',
    summary: '提供 Microsoft 365 辦公軟體、Azure 雲端服務、Windows 作業系統及 Xbox 遊戲相關產品。',
    source: { label: 'Microsoft 年報', href: 'https://www.microsoft.com/investor/reports/ar26/' },
  },
  NFLX: {
    category: '影音串流與娛樂',
    summary: '經營影音串流平台，提供影集、電影和遊戲等娛樂內容。',
    source: { label: 'Netflix 年報（Form 10-K）', href: 'https://www.sec.gov/Archives/edgar/data/1065280/000106528026000034/nflx-20251231.htm' },
  },
  JPM: {
    category: '銀行與金融服務',
    summary: '提供個人與企業銀行服務，並經營投資銀行、金融交易處理及資產管理業務。',
    source: { label: 'JPMorganChase 2026 公司說明會', href: 'https://www.jpmorganchase.com/ir/news/2026/jpmc-company-update-2026' },
  },
  ASML: {
    category: '半導體製造設備',
    summary: '製造晶片生產所用的微影設備，讓晶片廠能把電路圖案印到晶圓上。',
    source: { label: 'ASML 公司介紹', href: 'https://www.asml.com/en/company/about-asml' },
  },
};

export function companyBrief(symbol: string): CompanyBrief | undefined {
  return Object.hasOwn(briefs, symbol) ? briefs[symbol] : undefined;
}

/** No fuzzy matches, cross-exchange fallback or category guessed from a company name. */
export function companyIndustry(universe: Universe, symbol: string, market: UniverseMarketKey) {
  const data = universe.markets[market];
  const row = data?.items.find((item) => item.symbol === symbol && item.profile);
  const source = market === 'US' ? 'Nasdaq' : symbol.endsWith('.TWO') ? '櫃買中心' : '證交所';
  if (row?.profile?.industry) return { value: industryName(row.profile.industry, market), source, sectorOnly: false };
  if (row?.profile?.sector) return { value: industryName(row.profile.sector, market), source, sectorOnly: true };
  return null;
}
