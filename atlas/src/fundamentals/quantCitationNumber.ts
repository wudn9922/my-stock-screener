// Keep consistent with scripts/conservative_pe_citation_numbers.py. All
// comparisons are exact decimal digit/exponent identities, never floats.
const number = String.raw`(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?`;
const original = new RegExp(`^(${number})([%％])?$`);
const tokens = () => new RegExp(String.raw`(?<![0-9.,%％/＋+\-−])(${number})(?![0-9,/:＋+\-−]|\.[0-9])`, 'g');
const marker = /\[[Qq][0-9]+\]|［[Qq][0-9]+］/g;
const clause = /[。；;！？!?\r\n]+|(?<![0-9])\.(?=\s|$)/;
const periods = () => /(?<![0-9])((?:19|20)[0-9]{2})(?:[./-](0?[1-9]|1[0-2])(?:[./-](0?[1-9]|[12][0-9]|3[01]))?|年(?:\s*(0?[1-9]|1[0-2])月(?:\s*(0?[1-9]|[12][0-9]|3[01])日?)?)?|Q([1-4]))(?![0-9])/gi;
const quarters = () => /(?<![0-9])((?:19|20)[0-9]{2})\s*(?:年\s*)?(?:Q\s*([1-4])|(?:第\s*)?([一二三四1-4])\s*季)(?![0-9])|(?<![A-Za-z0-9])Q([1-4])\s+((?:19|20)[0-9]{2})(?![0-9])/gi;
const quarterMap: Record<string, string> = { 一: '1', 二: '2', 三: '3', 四: '4' };
const fy = () => /(?<![A-Za-z0-9])FY\s*((?:19|20)[0-9]{2})(?![0-9])/gi;
const codes = 'TWD|USD|EUR|JPY|GBP|CAD|CHF|CNY|HKD';
const twd: Record<string, number> = { 元: 0, 千元: 3, 萬元: 4, 百萬元: 6, 億元: 8, 十億元: 9,
  新臺幣元: 0, 新台幣元: 0, 新臺幣千元: 3, 新台幣千元: 3 };
const usd: Record<string, number> = { 美元: 0, 千美元: 3, 萬美元: 4, 百萬美元: 6, 億美元: 8 };
const wordScale: Record<string, number> = { thousand: 3, million: 6, billion: 9 };
const unitWords = [...Object.keys(twd), ...Object.keys(usd)].sort((a, b) => b.length - a.length).join('|');
const suffix = new RegExp(String.raw`^\s*([%％]|百分點|個百分點|比例|比率|ratio\b|倍|(?:thousand|million|billion)\s+(?:${codes})\b|(?:${codes})\b|${unitWords}|億|萬|千|百萬)`, 'i');
const prefix = new RegExp(String.raw`(?:(NT\$|US\$|新臺幣|新台幣|(?:${codes})\b)|(ratio|比率|比例))\s*[:：]?\s*$`, 'i');
const unsupported = new Set(['百分點', '個百分點', '倍']);
// A bare Chinese scale (2,630億) is an amount only after an explicit currency
// prefix such as NT$, 新台幣 or USD; alone it could count shares or units.
const bareScale: Record<string, number> = { 千: 3, 萬: 4, 百萬: 6, 億: 8 };
// Full-width digits, Latin letters and ％ ［ ］ ＋ － ． ＄ fold to ASCII; clause
// punctuation (，；：！？) is left alone. Same table as the Python fold().
const fullWidth = /[\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A\uFF05\uFF3B\uFF3D\uFF0B\uFF0D\uFF0E\uFF04]/g;
const fold = (text: string) => text.replace(fullWidth, char => String.fromCharCode(char.charCodeAt(0) - 0xFEE0));
const currencies: Record<string, string> = { 'NT$': 'TWD', 'US$': 'USD', 新臺幣: 'TWD', 新台幣: 'TWD' };

type Receipt = { id: string; number: string; excerpt: string; source: string; date: string; period: string | null };
type Measure = { kind: 'money' | 'scalar' | 'ratio'; currency: string; amount: string };

function exact(raw: string, shift: number): string | null {
  const [major, fraction = ''] = raw.replaceAll(',', '').split('.');
  let digits = (major + fraction).replace(/^0+/, '');
  if (raw.replace(/[,.]/g, '').length > 24) return null;
  if (!digits) return '0';
  const originalSize = digits.length;
  digits = digits.replace(/0+$/, '');
  return `${digits}e${originalSize - digits.length + shift - fraction.length}`;
}

function tokenMeasure(token: RegExpMatchArray, text: string, allowTwd: boolean): Measure | null {
  const left = text.slice(0, token.index!);
  const right = text.slice(token.index! + token[0].length);
  if (/[-−]\s*$/.test(left)) return null;
  const lead = prefix.exec(left);
  const follow = suffix.exec(right);
  const currencyBefore = lead?.[1]?.toUpperCase();
  const declared = currencyBefore ? currencies[currencyBefore] ?? currencyBefore : '';
  const unit = follow?.[1] ?? '';
  let kind: Measure['kind'] = 'scalar', currency = '', shift = 0;
  if (unit === '%' || unit === '％') {
    if (declared) return null;
    kind = 'ratio';
    shift = -2;
  } else if (Object.hasOwn(bareScale, unit)) {
    // 2,630億股 or 2,630億營收: another word follows, so not provably money.
    if (!declared || /^[A-Za-z\u3400-\u9fff]/.test(right.slice(follow![0].length))) return null;
    kind = 'money'; currency = declared; shift = bareScale[unit];
  } else if (unsupported.has(unit)) {
    return null;
  } else if (['ratio', '比例', '比率'].includes(unit.toLowerCase()) || lead?.[2]) {
    if (declared || (unit && !['ratio', '比例', '比率'].includes(unit.toLowerCase()))) return null;
    kind = 'ratio';
  } else if (Object.hasOwn(twd, unit)) {
    if (!allowTwd && !unit.startsWith('新臺幣') && !unit.startsWith('新台幣') && declared !== 'TWD') return null;
    kind = 'money'; currency = 'TWD'; shift = twd[unit];
  } else if (Object.hasOwn(usd, unit)) {
    kind = 'money'; currency = 'USD'; shift = usd[unit];
  } else if (codes.split('|').includes(unit.toUpperCase())) {
    kind = 'money'; currency = unit.toUpperCase();
  } else if (unit) {
    const [multiple, ccy] = unit.toLowerCase().split(/\s+/);
    kind = 'money'; currency = ccy.toUpperCase(); shift = wordScale[multiple];
  } else if (declared) {
    kind = 'money'; currency = declared;
  } else if (/^[A-Za-z$]/.test(right)) {
    return null;
  }
  if (declared && currency !== declared) return null;
  const amount = exact(token[1], shift);
  return amount === null ? null : { kind, currency, amount };
}

function same(a: Measure | null, b: Measure | null): boolean {
  return a !== null && b !== null && a.kind === b.kind && a.currency === b.currency && a.amount === b.amount;
}

function expected(receipt: Receipt): Measure | null {
  const row = { ...receipt, number: fold(receipt.number), excerpt: fold(receipt.excerpt) };
  const raw = original.exec(row.number);
  if (!raw) return null;
  if (raw[2]) {
    const amount = exact(raw[1], -2);
    return amount === null ? null : { kind: 'ratio', currency: '', amount };
  }
  const observed = [...row.excerpt.matchAll(tokens())]
    .filter(token => token[1] === raw[1])
    .map(token => tokenMeasure(token, row.excerpt, row.source === 'official-quarterly'));
  return observed.length && observed.every(result => same(result, observed[0])) ? observed[0] : null;
}

function rightPeriod(receipt: Receipt, text: string): boolean {
  const allowed = [receipt.period, receipt.date].filter((value): value is string => value !== null);
  for (const [, year, q, zh, preceding, laterYear] of text.matchAll(quarters())) {
    if (!allowed.includes(`${year || laterYear}Q${q || (zh ? quarterMap[zh] ?? zh : preceding)}`)) return false;
  }
  for (const match of text.replace(quarters(), '').matchAll(periods())) {
    const [, year, m, d, zhMonth, zhDay, quarter] = match;
    const month = m || zhMonth, day = d || zhDay;
    const key = quarter ? `${year}Q${quarter}`
      : month ? `${year}-${month.padStart(2, '0')}${day ? '-' + day.padStart(2, '0') : ''}` : year;
    if (!allowed.some(p => p === key || ([4, 7].includes(key.length) && p.startsWith(key + '-'))
      || (key.length === 4 && p.startsWith(key + 'Q')))) return false;
  }
  return [...text.matchAll(fy())].every(match => allowed.some(p => p.startsWith(match[1])));
}

export function trustedCitationNumber(row: Receipt, text: string): boolean {
  const target = expected(row);
  if (!target) return false;
  return fold(text).split(clause).some(piece => {
    const markers = piece.match(marker);
    // The same id may repeat in one clause; another id may not.
    if (!markers || new Set(markers).size !== 1 || markers[0] !== `[${row.id}]` || !rightPeriod(row, piece)) return false;
    const value = piece.replace(marker, '').replace(quarters(), '').replace(periods(), '').replace(fy(), '');
    return [...value.matchAll(tokens())].some(token => same(tokenMeasure(token, value, target.currency === 'TWD'), target));
  });
}
