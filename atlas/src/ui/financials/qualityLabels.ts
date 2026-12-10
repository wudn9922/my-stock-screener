import type { QualityLevel } from '../../fundamentals/FinancialHistory';

export const LEVEL_TEXT: Record<QualityLevel, string> = {
  good: '歷史品質佳',
  partial: '部分缺漏',
  limited: '資料有限',
};
