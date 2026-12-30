import { describe, expect, it } from 'vitest';
import { readableScoreLines, reportScoreDate } from '../src/pages/indexScore';

describe('市場日報均線與評分日期', () => {
  it('uses the index observation day, and never invents a day for undated scores', () => {
    expect(reportScoreDate('2026-12-29')).toBe('12/29 收盤');
    expect(reportScoreDate(null)).toBe('日報日期未確認');
    expect(reportScoreDate('')).toBe('日報日期未確認');
  });

  it.each([
    ['偏空', -2, '-2'],
    ['偏多', 1, '+1'],
    ['多空不明', 0, '0'],
    ['看多', 3, '+3'],
    ['看空', -3, '-3'],
  ] as const)('shows the signed net score for %s, never a count of MAs above price', (label, score, sign) => {
    const line = '   ├ 均線: ' + label + ' (' + score + '/3MA - 23/29/62)';
    expect(readableScoreLines(line)).toBe('   ├ 均線：' + label + '，3 條均線合計 ' + sign + ' 分（MA23、MA29、MA62）');
  });

  it('leaves unrelated or inconsistent messages untouched', () => {
    const raw = '💡 台灣加權指數\n   ├ 均線: 偏空 (-2/3MA - 23/29)\n   └  多頭趨勢中的空頭走勢';
    expect(readableScoreLines(raw)).toBe(raw);
  });
});
