import { serializeRoute, type Route } from '../app/routes';

export type DataStatusNavigate = (route: Route) => void;

/** Use the same in-app navigation and shareable URL as every other stock destination. */
export function DataStatusStockLink({ symbol, page, navigate }: {
  symbol: string;
  page: 'chart' | 'financials';
  navigate: DataStatusNavigate;
}) {
  const route: Route = { page, symbol };
  return <a className="data-status-stock-link" href={serializeRoute(route)} onClick={event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(route);
  }}>{symbol}</a>;
}
