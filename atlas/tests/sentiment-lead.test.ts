import { expect, it } from 'vitest';
import { cohortLead } from '../src/pages/SentimentPage';

const layer = (sample_size: number, bullish_pct: number, bearish_pct: number, basis_note: string | null = null) => ({
  sample_size, bullish_pct, bearish_pct, neutral_pct: 100 - bullish_pct - bearish_pct, wow_change_pp: null, basis_note,
});

it('never leads with a layer the report marks as not counted, whatever its sample size', () => {
  const youtube = layer(1001, 48.7, 37.3, '【待分類校正】比例待校正後再定版。');
  for (const tag of ['【信度不足，暫不採計】', '【標籤更正：信度不足，暫不採計】']) {
    const retail = layer(2519, 45.5, 42, `${tag}人工標註驗證未通過。`);
    expect(cohortLead({ retail, youtube, analysts: null })).toMatchObject({ key: 'youtube', percent: 48.7, sampleSize: 1001 });
    expect(cohortLead({ retail, youtube: null, analysts: null })).toBeNull();
  }
});

it('keeps a counted layer whose note only mentions excluded items in its text', () => {
  const retail = layer(5611, 44.2, 35.9, '【待分類校正】離題留言不採計，已自分母排除。');
  expect(cohortLead({ retail, youtube: layer(1244, 15.7, 15.8), analysts: null })).toMatchObject({ key: 'retail', percent: 44.2 });
});
