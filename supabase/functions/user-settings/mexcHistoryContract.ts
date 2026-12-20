// A closed position is a cumulative exchange position, not a second cash flow.
export interface MexcClosedPosition {
  id: string;
  symbol: string;
  side: 'long' | 'short';
  leverage: string;
  quantity: string;
  entryPrice: string;
  exitPrice: string;
  realized: string;
  fees: string | null;
  funding: string | null;
  openedAt: string;
  updatedAt: string;
  closedAt: string | null;
  partial: boolean;
}
export interface MexcHistoryPage {
  rows: MexcClosedPosition[];
  more: boolean;
  realized: string | null;
  syncedAt: string | null;
  complete: boolean;
  latestClosedDay: string | null;
}
