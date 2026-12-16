export const taiwanAdrs = [
  { symbol: 'TSM', name: '台積電', ticker: '2330' },
  { symbol: 'UMC', name: '聯電', ticker: '2303' },
  { symbol: 'ASX', name: '日月光投控', ticker: '3711' },
  { symbol: 'CHT', name: '中華電', ticker: '2412' },
];

/** Small curated aliases, used only to discover already-known issuers. */
export const taiwanEnglishNames = [
  { ticker: '2330', name: '台積電', aliases: ['TSMC', 'Taiwan Semiconductor Manufacturing'] },
  { ticker: '2454', name: '聯發科', aliases: ['MediaTek'] },
  { ticker: '2317', name: '鴻海', aliases: ['Foxconn', 'Hon Hai'] },
  { ticker: '2303', name: '聯電', aliases: ['UMC', 'United Microelectronics'] },
  { ticker: '3711', name: '日月光投控', aliases: ['ASE', 'ASE Technology'] },
] as const;

const aliasKey = (value: string) => value.toLowerCase().replace(/[^a-z0-9]/g, '');
export function matchTaiwanEnglishNames(query: string) {
  const key = aliasKey(query);
  if (key.length < 3 || /[^a-z0-9. &-]/i.test(query)) return [];
  return taiwanEnglishNames.filter(row => row.aliases.some(alias => aliasKey(alias) === key || key.length >= 4 && aliasKey(alias).startsWith(key)));
}
