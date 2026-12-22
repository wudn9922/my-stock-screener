import { createContext } from 'react';

/** The desktop overview strip the signal cards put their headline numbers in; null on phone and tablet. */
export const SignalOverviewSlot = createContext<HTMLElement | null>(null);
/** In the order the cards follow on the page. */
export const SIGNAL_LABELS = {
  margin: '融資餘額溫度', warning: '多頭末期警示', 'breakout-warning': '突破達成率警示', breakouts: '突破後五日守住', breadth: '站上 MA20',
} as const;
export type SignalKey = keyof typeof SIGNAL_LABELS;
export const signalCardId = (signal: SignalKey) => `signal-${signal}`;
