const reasons = {
  'missing-key': '未設定即時來源', 'outside-session': '非盤中讀取時段',
  unsupported: '不支援此商品或週期', unavailable: '即時來源暫不可用', timeout: '即時來源逾時',
  'rate-limit': '即時來源達流量上限', 'invalid-data': '即時資料未通過驗證', 'wrong-date': '非今日行情',
  'incomplete-coverage': '即時來源缺少已完成 K 棒',
  'cross-check': '與已完成 K 棒交叉驗證不符', 'no-overlap': '尚無可比對的已完成 K 棒',
  legacy: '即時來源未啟用',
} as const;

export type RealtimeStatus = { kind: 'fugle'; formingAt: number | null; observedAt?: number; crossVerified: boolean; comparableShares: boolean }
  | { kind: 'fugle-history'; date:string }
  | { kind: 'yahoo'; reason: keyof typeof reasons };

export const twRealtimeLabel = (status: RealtimeStatus) => status.kind === 'fugle' ? (status.crossVerified ? '富果即時' : '富果即時（未交叉驗證）')
  : status.kind === 'fugle-history' ? '富果歷史分 K · 最後交易日 ' + status.date
  : 'Yahoo 延遲約 20 分（' + reasons[status.reason] + '）';


export function unknownRealtimeReason(value: unknown): keyof typeof reasons {
  return typeof value === 'string' && Object.hasOwn(reasons, value) ? value as keyof typeof reasons : value === undefined ? 'legacy' : 'unavailable';
}
