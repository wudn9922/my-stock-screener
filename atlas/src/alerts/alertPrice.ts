/** Applied on creation; older saved alerts remain readable. */
export const alertPriceError = '請輸入大於零的有效提醒價格。';
export const validAlertPrice = (value: number | undefined): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;
