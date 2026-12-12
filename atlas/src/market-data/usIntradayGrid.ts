// NY regular trading opens at 09:30 in either DST offset. For these divisors of
// an hour, the matching epoch phase is :30, not UTC :00 for a 60-minute bar.
export function usGridMinutes(tf?: string): number | undefined {
  return tf === '5m' ? 5 : tf === '15m' ? 15 : tf === '30m' ? 30 : tf === '1H' ? 60 : undefined;
}
export function usGridStart(time: number, tf?: string): number | undefined {
  const minutes = usGridMinutes(tf);
  return minutes === undefined ? undefined : time - (time - 1800) % (minutes * 60);
}
