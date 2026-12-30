import { accessState } from '../auth/access';
import { canPersist, getStorageContextKey, userStorage } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import {
  emptyHoldings,
  decimalText, holdingDecimal, brokerOpeningCash,
  replaceAccount, replaceWithSales, isImportSaleAdjustment,
  type ImportSale,
  validateHoldingsDocument,
  validateCashAdjustmentInput,
  type CashAdjustment,
  type HoldingAccount,
  type Holding,
  type HoldingsDocument,
} from './model';

const KEY = 'holdings:v1';
const inactiveSnapshot = { document: emptyHoldings(), error: '', loading: false };
/** The database restarts the ledger only when the saved text of the amount differs. Writing the same
 * number the other way (300000 and 300000.0) restarts it in that one update, so the amount is never
 * cleared on the way and a lost request leaves the old start or the new one. */
function sameAmountAnew(amount: string) {
  const shortest = decimalText(amount);
  const other = shortest !== amount ? shortest : amount.includes('.') ? amount + '0' : amount + '.0';
  return holdingDecimal(other);
}
export class HoldingsStore {
  private readonly context = getStorageContextKey();
  private readonly mode = accessState.getSnapshot().storageMode;
  private listeners = new Set<() => void>();
  private snapshot: { document: HoldingsDocument; error: string; loading: boolean } = {
    document: emptyHoldings(),
    error: '',
    loading: false,
  };
  private blocked = false;
  constructor() {
    if (this.mode === 'cloud') return;
    try {
      const raw = userStorage.getItem(KEY);
      if (raw) this.snapshot = { ...this.snapshot, document: validateHoldingsDocument(JSON.parse(raw)) };
    } catch {
      this.blocked = true;
      this.snapshot = { ...this.snapshot, error: '此裝置的持股資料無法讀取，已停止寫入以保護原資料。' };
    }
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  getSnapshot = () => (this.context === getStorageContextKey() ? this.snapshot : inactiveSnapshot);
  private active() {
    if (this.context !== getStorageContextKey() || (this.mode === 'device' && !canPersist()))
      throw new Error('帳號或儲存權限已變更，請重新操作。');
  }
  private set(update: Partial<typeof this.snapshot>) {
    this.active();
    this.snapshot = { ...this.snapshot, ...update };
    this.listeners.forEach((listener) => listener());
  }
  async reload() {
    this.active();
    if (this.mode !== 'cloud') return;
    this.set({ loading: true, error: '' });
    try {
      const document = validateHoldingsDocument(await holdingsContextApi(this.context, 'holdings.list'));
      this.set({ document });
    } catch {
      if (this.context === getStorageContextKey()) this.set({ error: '無法載入雲端持股，請確認服務已啟用後重試。' });
    } finally {
      if (this.context === getStorageContextKey()) this.set({ loading: false });
    }
  }
  async replace(account: HoldingAccount, holdings: Holding[]) {
    this.active();
    if (this.blocked) throw new Error('儲存空間無法讀取，原資料保持不變。');
    const next = replaceAccount(this.snapshot.document, account, holdings);
    await this.write(next, 'holdings.replaceAccount', {
      account: next.accounts.find((entry) => entry.account.id === account.id)!.account,
      holdings,
      expectedRevision: this.snapshot.document.accounts.find((a) => a.account.id === account.id)?.revision ?? null,
    });
  }
  async replaceSales(account: HoldingAccount, holdings: Holding[], sales: ImportSale[], revision: number) {
    this.active();
    const previous = this.snapshot.document.accounts.find(row=>row.account.id===account.id);
    if (!previous || previous.revision !== revision) throw new Error('持股已更新，請重新預覽。');
    const now = new Date().toISOString();
    const at = previous.account.principalSetAt && now <= previous.account.principalSetAt
      ? new Date(Date.parse(previous.account.principalSetAt)+1).toISOString() : now;
    const next = replaceWithSales(this.snapshot.document,account,holdings,sales,revision,at);
    const saved = await this.write(next, 'holdings.replaceWithSales', {account, holdings, sales, expectedRevision:revision});
    const updated = saved.accounts.find(row=>row.account.id===account.id);
    if (!updated || updated.revision<=revision || !sales.every(sale=>updated.account.cashAdjustments?.some(a=>a.id===sale.id)))
      throw new Error('未能確認賣款入帳，請重新載入。');
  }
  async setPrincipal(id: string, principal: string | null) {
    this.active();
    const previous = this.snapshot.document.accounts.find((entry) => entry.account.id === id);
    if (!previous) throw new Error('帳戶不存在，請重新載入。');
    const account = { ...previous.account };
    if (principal === null) delete account.principal;
    else account.principal = holdingDecimal(principal);
    account.principalSetAt = new Date().toISOString(); // An actual local edit, never legacy decode.
    delete account.principalOpening; // Device accounts have no linked statement source.
    const next = validateHoldingsDocument({
      version: 1,
      accounts: this.snapshot.document.accounts.map((entry) =>
        entry.account.id === id ? { ...entry, account, revision: entry.revision + 1 } : entry,
      ),
    });
    const restart = principal !== null && principal === previous.account.principal;
    await this.write(next, 'holdings.setPrincipal', { accountId: id,
      principal: restart ? sameAmountAnew(principal) : principal, expectedRevision: previous.revision });
    // The amount alone proves nothing here: only a new start shows that the restart was saved.
    if (restart && this.mode === 'cloud' && this.snapshot.document.accounts.find(entry => entry.account.id === id)
      ?.account.principalSetAt === previous.account.principalSetAt) throw new Error('總資金沒有重新起算，請重新載入後核對。');
  }
  async initializeCash(id: string, cash: string, receiptId: string) {
    this.active();
    const entry = this.snapshot.document.accounts.find(row => row.account.id === id);
    if (this.mode !== 'cloud' || !entry?.account.principal) throw new Error('請先載入已連結的帳戶。');
    await this.write(this.snapshot.document,'holdings.initializeCash', {
      accountId:id,cash:brokerOpeningCash(cash),receiptId,expectedRevision:entry.revision,
    });
  }
  async confirmCashBoundary(id:string,tradeId:string,since:string,included:boolean) {
    this.active();
    const entry=this.snapshot.document.accounts.find(e=>e.account.id===id);
    if(this.mode!=='cloud'||!entry||entry.account.principalSetAt!==since) throw new Error('請重新載入起點。');
    await this.write(this.snapshot.document,'holdings.confirmCashBoundary',{
      accountId:id,tradeId,since,included,expectedRevision:entry.revision,
    });
  }
  async adjustCash(id: string, input: Omit<CashAdjustment, 'at'>) {
    this.active();
    const previous = this.snapshot.document.accounts.find(entry => entry.account.id === id);
    if (!previous?.account.principal) throw new Error('請先設定本金。');
    const adjustment = validateCashAdjustmentInput(input);
    if (isImportSaleAdjustment(adjustment.note)) throw new Error('匯入成交備註僅由持股匯入建立。');
    const existing = previous.account.cashAdjustments?.find(item => item.id === adjustment.id);
    if (existing && existing.note===adjustment.note && existing.amount===adjustment.amount) return;
    const account = {...previous.account,
      cashAdjustments:[...(previous.account.cashAdjustments ?? []), {...adjustment,at:new Date().toISOString()}]};
    const next = validateHoldingsDocument({
      version:1,accounts:this.snapshot.document.accounts.map(entry=>
        entry.account.id===id ? {...entry,account,revision:entry.revision+1} : entry),
    });
    await this.write(next,'holdings.adjustCash',{accountId:id,adjustment,expectedRevision:previous.revision});
  }

  async removeAccount(id: string) {
    this.active();
    const previous = this.snapshot.document.accounts.find((a) => a.account.id === id);
    if (!previous) return;
    await this.write(
      { version: 1, accounts: this.snapshot.document.accounts.filter((a) => a.account.id !== id) },
      'holdings.deleteAccount',
      { accountId: id, expectedRevision: previous.revision },
    );
  }
  /** MEXC replies are verified, same-owner cloud documents; never persisted locally. */
  acceptCloudDocument(document: unknown) {
    this.active();
    if (this.mode !== 'cloud') throw new Error('MEXC 同步需要雲端儲存授權。');
    this.set({ document: validateHoldingsDocument(document), error: '' });
  }
  private async write(next: HoldingsDocument, action: string, payload: Record<string, unknown>) {
    this.active();
    if (this.blocked || this.snapshot.loading || this.snapshot.error) throw new Error('請先成功載入持股，再進行修改。');
    let document: HoldingsDocument;
    try {
      if (this.mode === 'cloud')
        document = validateHoldingsDocument(await holdingsContextApi(this.context, action, payload));
      else {
        document = validateHoldingsDocument(next);
        userStorage.setItem(KEY, JSON.stringify(document));
      }
    } catch {
      throw new Error('無法確認持股儲存結果，請重新載入確認後再試。');
    }
    this.set({ document, error: '' });
    return document;
  }
}
let current: { context: string; store: HoldingsStore } | undefined;
export function holdingsStore() {
  const context = getStorageContextKey();
  if (current?.context !== context) current = { context, store: new HoldingsStore() };
  return current.store;
}
