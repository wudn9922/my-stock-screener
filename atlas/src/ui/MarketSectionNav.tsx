import type { PageProps } from '../pages/pageProps';
import { serializeRoute } from '../app/routes';
import type { MarketSection, MarketSectionRoutes } from '../app/marketSections';

const SECTIONS: readonly (readonly [MarketSection, string])[] = [
  ['markets', '大盤'], ['world', '全球'], ['themes', '題材'], ['rankings', '排行'], ['warrants', '權證'],
];

/** 市場 sections: one tap to each market area; every page keeps its own selectors unchanged. */
export function MarketSectionNav({ active, routes, navigate }: {
  active: MarketSection; routes: MarketSectionRoutes; navigate: PageProps['navigate'];
}) {
  return <nav className="market-section-nav" aria-label="市場分頁">
    {SECTIONS.map(([section, label]) => (
      <a key={section} href={serializeRoute(routes[section])} aria-current={active === section ? 'page' : undefined}
        className={active === section ? 'active' : ''} onClick={event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          navigate(routes[section]);
        }}>{label}</a>
    ))}
  </nav>;
}
