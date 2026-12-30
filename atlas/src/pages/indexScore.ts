/** Publication date of the actual index score, never the newer quote or the report build. */
export function reportScoreDate(asOf?: string | null): string {
  const date = asOf?.match(/^\d{4}-(\d{2})-(\d{2})$/);
  return date ? `${date[1]}/${date[2]} 收盤` : '日報日期未確認';
}

// Python counts +1, 0 or -1 per MA; a net score is not a count of MAs crossed.
// Transform only the generated MA line, not the LINE payload or unrelated free text.
export function readableScoreLines(text: string): string {
  return text.replace(/^([ \t]*├[ \t]*)均線[:：][ \t]*(看多|偏多|多空不明|偏空|看空)[ \t]+\(([+-]?\d+)\/(\d+)MA - (\d+(?:\/\d+)*)\)$/gm,
    (raw, prefix: string, label: string, scoreText: string, countText: string, periodText: string) => {
      const score = Number(scoreText), count = Number(countText);
      const periods = periodText.split('/');
      if (periods.length !== count || Math.abs(score) > count) return raw;
      const signed = score > 0 ? '+' + score : String(score);
      return `${prefix}均線：${label}，${count} 條均線合計 ${signed} 分（${periods.map(period => 'MA' + period).join('、')}）`;
    });
}
