import { SCREENER_HOSTING } from '../app/HostingMode';
import { isLineClient, lineGuestOnly, refreshLineIdentity, type LineIdentity } from '../cloud/lineIdentity';
import { ACCOUNT_KEY, accountPost, SETTINGS_URL, type AccountIdentity } from './accountCredential';
import { emailAuthEnabled, emailAccessToken, emailAccountAction, emailSession, subscribeEmailAuth } from './emailAuth';
import { forgetDevice } from '../cloud/deviceSession';

export type StorageMode = 'none' | 'device' | 'cloud';
export interface AccessSnapshot {
  ready: boolean;
  /** The first server check has finished (ready may come earlier, as a temporary guest). */
  settled: boolean;
  userId: string | null;
  isAdmin: boolean;
  breakoutMonitoring?: boolean;
  storageMode: StorageMode;
  revision: string;
  epoch: number;
  error: string | null;
  emailAccount?: { email: string; authUserId: string; needsLink: boolean | null; lineUserId: string | null };
}
export interface VerifiedAccess {
  userId: string;
  isAdmin: boolean;
  breakoutMonitoring?: boolean;
  storageMode: StorageMode;
  revision: string;
}
const USER_ID = /^U[0-9a-f]{32}$/;

/** Every grant is resolved from a server-verified account credential. */
export class AccessController {
  private snapshot: AccessSnapshot;
  private listeners = new Set<() => void>();
  private identity: AccountIdentity | null = null;
  private request = 0;
  private initial: Promise<AccessSnapshot> | null = null;
  constructor(
    private readonly scoped = SCREENER_HOSTING,
    private readonly identify: () => Promise<LineIdentity | null> = refreshLineIdentity,
    private readonly fetcher: typeof fetch = (...args) => fetch(...args),
  ) {
    this.snapshot = { ready: !scoped, settled: !scoped, userId: null, isAdmin: false, storageMode: scoped ? 'none' : 'device', revision: scoped ? 'guest' : 'standalone', epoch: 0, error: null };
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  getSnapshot = () => this.snapshot;
  private publish(next: Omit<AccessSnapshot, 'epoch' | 'settled'>, settled = this.snapshot.settled) {
    const previous = this.snapshot;
    const changed = previous.ready !== next.ready || previous.userId !== next.userId || previous.storageMode !== next.storageMode || previous.isAdmin !== next.isAdmin || previous.breakoutMonitoring !== next.breakoutMonitoring || previous.revision !== next.revision || previous.emailAccount?.authUserId !== next.emailAccount?.authUserId;
    this.snapshot = { ...next, settled, epoch: previous.epoch + Number(changed) };
    this.listeners.forEach((listener) => listener());
    return this.snapshot;
  }
  private temporary(userId: string | null = null, error: string | null = null, settled = this.snapshot.settled) {
    return this.publish({ ready: true, userId, isAdmin: false, storageMode: 'none', revision: userId ? 'unverified' : 'guest', error }, settled);
  }
  allowGuestWhileLoading() {
    if (!this.snapshot.ready) this.temporary();
  }
  initialize() {
    this.initial ??= this.refresh();
    return this.initial.then(() => this.snapshot);
  }
  async refresh(): Promise<AccessSnapshot> {
    if (!this.scoped) return this.snapshot;
    const request = ++this.request;
    let candidate: AccountIdentity | null = null;
    let emailAccount: AccessSnapshot['emailAccount'];
    try {
      const session = emailAuthEnabled && !lineGuestOnly() && !isLineClient() ? await emailSession() : null;
      if (request !== this.request) return this.snapshot;
      if (session?.user.email) {
        const authUserId = session.user.id;
        emailAccount = { authUserId, email: session.user.email, needsLink: null, lineUserId: null };
        if (this.snapshot.emailAccount?.authUserId !== authUserId) {
          this.identity = null;
          this.publish({ ready: true, userId: null, isAdmin: false, storageMode: 'none', revision: 'unverified', error: null, emailAccount });
        } else {
          emailAccount = this.snapshot.emailAccount;
        }
        const account = await emailAccountAction('account.status', session.access_token, {}, this.fetcher);
        if (request !== this.request || !emailAccessToken(authUserId)) return this.snapshot;
        emailAccount = { ...emailAccount, needsLink: account.needsLink, lineUserId: account.needsLink ? null : account.lineUserId };
        if (account.needsLink) {
          this.identity = null;
          return this.publish({ ready: true, userId: null, isAdmin: false, storageMode: 'none', revision: 'needs-link', error: null, emailAccount }, true);
        }
        candidate = { kind: 'email', userId: account.accountKey, idToken: () => emailAccessToken(authUserId) };
      } else {
        candidate = await this.identify();
      }
    } catch (error) {
      if (request !== this.request) return this.snapshot;
      this.identity = null;
      if (emailAccount || this.snapshot.emailAccount) {
        return this.publish({ ready: true, userId: null, isAdmin: false, storageMode: 'none', revision: 'unverified',
          emailAccount: emailAccount ?? this.snapshot.emailAccount, error: error instanceof Error ? error.message : '無法確認信箱登入。' }, true);
      }
    }
    if (request !== this.request) return this.snapshot;
    // Drop old account views before asking for a new account's grant.
    if (candidate?.userId !== this.identity?.userId || candidate?.kind !== this.identity?.kind) {
      this.identity = null;
      if (emailAccount) this.publish({ ready: true, userId: null, isAdmin: false, storageMode: 'none', revision: 'unverified', error: null, emailAccount });
      else this.temporary(candidate?.userId ?? null);
    }
    const token = candidate?.idToken();
    if (!candidate || !(candidate.kind === 'email' ? ACCOUNT_KEY : USER_ID).test(candidate.userId) || !token) {
      this.identity = null;
      return this.temporary(null, null, true);
    }
    this.identity = candidate;
    try {
      const response = await this.fetcher(import.meta.env?.VITE_SETTINGS_API_URL || SETTINGS_URL, {
        ...accountPost('access.get', token, candidate.kind === 'email'),
        signal: AbortSignal.timeout(15000), cache: 'no-store',
      });
      const envelope = await response.json() as { ok?: boolean; data?: Partial<VerifiedAccess>; error?: string };
      if (request !== this.request) return this.snapshot;
      // A revoked or expired remembered device is forgotten; network and server errors keep it.
      if (candidate.kind === 'device' && response.status === 401) {
        forgetDevice(false);
        this.identity = null;
        return this.temporary(null, '此裝置的登入已失效，請重新登入。', true);
      }
      if (!candidate.idToken()) {
        this.identity = null;
        return this.temporary(null, '登入身分已變更或過期，目前操作僅暫存。', true);
      }
      const grant = envelope.data;
      if (!response.ok || !envelope.ok || !grant || grant.userId !== candidate.userId || typeof grant.isAdmin !== 'boolean' || !['none', 'device', 'cloud'].includes(grant.storageMode ?? '') || typeof grant.revision !== 'string')
        throw new Error('無法確認儲存授權，目前操作僅暫存。');
      return this.publish({ ready: true, userId: grant.userId, isAdmin: grant.isAdmin, breakoutMonitoring: grant.breakoutMonitoring === true && grant.storageMode === 'cloud', storageMode: grant.storageMode as StorageMode, revision: grant.revision, error: null, emailAccount }, true);
    } catch (error) {
      if (request !== this.request) return this.snapshot;
      const message = error instanceof Error ? error.message : '無法確認儲存授權，目前操作僅暫存。';
      if (emailAccount) return this.publish({ ready: true, userId: null, isAdmin: false, storageMode: 'none', revision: 'unverified', error: message, emailAccount }, true);
      return this.temporary(candidate.userId, message, true);
    }
  }
  authenticatedIdentity() {
    if (!this.identity?.idToken() || this.identity.userId !== this.snapshot.userId) return null;
    return this.identity;
  }
  async requireCloud() {
    await this.initialize();
    const identity = this.authenticatedIdentity();
    if (!identity || this.snapshot.storageMode !== 'cloud') throw new Error('此帳號未獲雲端儲存授權。');
    return identity;
  }
}

export const accessState = new AccessController();
export const initializeAccess = () => accessState.initialize();
export const refreshAccess = () => accessState.refresh();
export const requireCloudAccess = () => accessState.requireCloud();
export const currentIdentity = () => accessState.authenticatedIdentity();

/** Recheck logout, account changes, token expiry and administrator revocation without persisting a grant. */
export function startAccessRefresh() {
  if (!SCREENER_HOSTING) return () => {};
  const refresh = () => { if (document.visibilityState === 'visible') void refreshAccess(); };
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('focus', refresh);
  window.addEventListener('online', refresh);
  const timer = setInterval(refresh, 60_000);
  const unsubscribeEmail = emailAuthEnabled && !isLineClient() && !lineGuestOnly()
    ? subscribeEmailAuth(() => { void refreshAccess(); })
    : undefined;
  return () => { unsubscribeEmail?.(); clearInterval(timer); document.removeEventListener('visibilitychange', refresh); window.removeEventListener('focus', refresh); window.removeEventListener('online', refresh); };
}
