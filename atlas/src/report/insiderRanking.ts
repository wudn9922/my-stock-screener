import { INSIDER_MIN_AMOUNT, insiderBuysFor, insiderBuysUnconfirmed, insiderFirm, isInsiderManager, managerPurchases, type InsiderBuys } from './insiderBuys';
import type { GroupItem } from './schema';

/** US$1 million a day: thinner stocks are hard to trade and one purchase moves them. */
export const MIN_TURNOVER_US = 1_000_000;
/** Nobody buys half a company in the open market in 90 days: such a filing has a mistyped price or quantity. */
const MAX_SHARE_OF_COMPANY = 0.5;

/** `people`: most directors and officers buying; `amount`: their money; `holders`: owners of more than 10% and funds. */
export type InsiderList = 'people' | 'amount' | 'holders';
export interface InsiderRow {
  symbol: string;
  name: string;
  /** Directors and officers, or large holders, whose purchases are counted. */
  count: number;
  amount: number;
  lastDate: string;
  /** Roles of the managers in rank order, or the holders' names as filed. */
  who: string[];
  cluster: boolean;
  /** Amount as a share of the company's market value, 0–1. */
  share: number | null;
  priceChange: number | null;
}

const ROLES: readonly (readonly [string, RegExp])[] = [
  ['董事長', /(?<!vice[- ])chair(man|woman|person)?\b/i],
  ['執行長', /\bCEO\b|chief executive/i],
  ['財務長', /\bCFO\b|(chief|principal) financial/i],
  ['營運長', /\bCOO\b|chief operat/i],
];
/** Not the president of one division (`President - Foot Locker Intl`) or a vice president. */
const PRESIDENT = /^(?:(?:co-?)?founder (?:&|and) |interim )?pres(?:ident|\.)?(?: (?:and|&) [\w ]+)?$/i;
/** Company-wide titles in Chinese; every other officer is 主管 and a plain board member 董事. */
export function insiderRoles(title: string): string[] {
  const titles = title.split(' / ').filter(part => part !== '董事' && part !== '持股逾一成股東' && part !== '其他內部人');
  if (!titles.length) return ['董事'];
  const text = titles.join(' / ');
  const roles = ROLES.filter(([, pattern]) => pattern.test(text)).map(([role]) => role);
  return roles.length ? roles : [titles.some(part => PRESIDENT.test(part)) ? '總裁' : '主管'];
}
const ROLE_ORDER = [...ROLES.map(([role]) => role), '總裁', '主管', '董事'];

/** The first firm of a joint filing is the name people know. */
export const holderName = (names: string): string => insiderFirm(names) ?? names.split(' / ')[0]!;

export function rankInsiders(file: InsiderBuys, items: readonly GroupItem[], list: InsiderList): { rows: InsiderRow[]; implausible: number } {
  const rows: InsiderRow[] = [];
  let implausible = 0;
  for (const item of items) {
    const stock = insiderBuysFor(file, item.symbol);
    if (!stock || insiderBuysUnconfirmed(file, item.symbol) || (item.metrics?.turnover20 ?? 0) < MIN_TURNOVER_US) continue;
    let people = list === 'holders'
      ? stock.insiders.filter(person => person.amount >= INSIDER_MIN_AMOUNT && !isInsiderManager(person))
      : managerPurchases(stock);
    // Related funds file the same purchase once each.
    if (list === 'holders') people = people.filter((person, at) =>
      people.findIndex(other => other.amount === person.amount && other.lastDate === person.lastDate) === at);
    if (people.length < (list === 'people' ? 2 : 1)) continue;
    const amount = people.reduce((sum, person) => sum + person.amount, 0);
    const marketCap = item.profile?.marketCap ?? null;
    const share = marketCap === null ? null : amount / marketCap;
    if (share !== null && share > MAX_SHARE_OF_COMPANY) { implausible += 1; continue; }
    const who = list === 'holders'
      ? [...people].sort((a, b) => b.amount - a.amount).map(person => holderName(person.name))
      : [...new Set(people.flatMap(person => insiderRoles(person.title)))].sort((a, b) => ROLE_ORDER.indexOf(a) - ROLE_ORDER.indexOf(b));
    rows.push({ symbol: item.symbol, name: item.name, count: people.length, amount, who, share, cluster: stock.clusterBuy,
      lastDate: people.reduce((latest, person) => person.lastDate > latest ? person.lastDate : latest, ''),
      priceChange: item.metrics?.r21 ?? null });
  }
  rows.sort((a, b) => (list === 'people' ? b.count - a.count : 0) || b.amount - a.amount || a.symbol.localeCompare(b.symbol));
  return { rows, implausible };
}
