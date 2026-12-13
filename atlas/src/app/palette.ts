/**
 * Canvas and lightweight-charts require resolved colours, not CSS var() strings.
 * Keep these in sync with ui/base.css. Directional series must choose red/green via
 * upDownColors; warning, buy/sell and categorical colours are not price returns.
 */
export const palette = {
  bg: '#0B1120', grid: '#253857', border: '#344866', crosshair: '#8096B9', label: '#233552',
  text: '#F3F7FF', secondary: '#CEDAF0', axis: '#B4C4DE', accent: '#81BFFF', warn: '#FFCB7A',
  red: '#FF959E', green: '#5BE5BF', violet: '#CCB9FF',
  // Existing persisted drawing styles and indicator identities retain their defaults.
  // Trade actions stay separate from directional candles, regardless of red/green preference.
  entry: '#66DBBB', exit: '#F09BAA',
  drawing: '#5ca9ff', average: '#f0b35b', overlay: '#0B1120E6',
  orange: '#FFAA78', rose: '#FFA2D4', lime: '#C1DC87',
  band10: '#E2F0FF', band30: '#B4D9FF', band70: '#6FA5FB', band90: '#598EE0',
};
