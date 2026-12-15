import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react';
import { usePageActive } from '../app/pageActivity';
import { SCREENER_HOSTING } from '../app/HostingMode';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { StorageNotice } from '../auth/StorageNotice';
import type { CloudWatchlist } from './cloud';
import { cloudRestoreSession, cloudRowName, importCloudWatchlists } from './restore';
import { watchlistStore } from './store';

function hadAccount() {
  try { return globalThis.localStorage.getItem('atlas-had-account') === '1'; }
  catch { return false; }
}

export function CloudRestoreNotice({ inline = false, fallback }: { inline?: boolean; fallback?: ReactNode }) {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const active = usePageActive();
  const store = watchlistStore();
  useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  const context = getStorageContextKey();
  const userId = access.userId;
  const enabled = access.ready && access.storageMode === 'cloud' && !!userId;
  const [result, setResult] = useState<{ context: string; rows: CloudWatchlist[] } | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ context: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!active || !enabled || !userId || (!inline && cloudRestoreSession.isDismissed(userId))) return;
    let live = true;
    void cloudRestoreSession.discover(access, store).then(rows => {
      if (live && context === getStorageContextKey()) setResult({ context, rows });
    });
    return () => { live = false; };
  }, [active, enabled, userId, context, access, store, inline]);

  if (!access.ready) return inline ? <p>正在確認清單…</p> : null;
  if (SCREENER_HOSTING && (!userId || access.storageMode === 'none') && access.settled && hadAccount()) {
    return <section className="console-card" aria-label="個人清單登入提示">
      <p>目前未登入，個人清單已隱藏；登入後會恢復</p>
      {userId && <p className="muted">若已登入，請確認帳號的儲存授權。</p>}
      <StorageNotice variant="prompt" />
    </section>;
  }
  if (!enabled || !userId) return <>{fallback}</>;
  const rows = result?.context === context && (inline || (dismissed !== userId && !cloudRestoreSession.isDismissed(userId)))
    ? cloudRestoreSession.available(userId, result.rows, store) : [];
  const message = feedback?.context === context ? feedback.text : '';
  if (!rows.length && !message) return inline
    ? result?.context === context ? <>{fallback}</> : <p>正在查看雲端清單…</p>
    : null;
  const dismiss = () => {
    cloudRestoreSession.dismiss(userId);
    setDismissed(userId);
  };
  const restore = async () => {
    setBusy(true);
    try {
      const outcome = await importCloudWatchlists(store, rows);
      if (context !== getStorageContextKey()) return;
      const parts = [`已還原 ${outcome.restored.length} 份清單。`];
      if (outcome.skipped.length) parts.push(`格式無法辨識，已跳過：${outcome.skipped.join('、')}。`);
      if (outcome.failed.length) parts.push(`本機儲存失敗：${outcome.failed.join('、')}。`);
      if (outcome.existing.length) parts.push('本機已有的清單未覆蓋。');
      setFeedback({ context, text: parts.join('') });
      dismiss();
    } catch (error) {
      if (context === getStorageContextKey()) setFeedback({ context, text: error instanceof Error ? error.message : '還原未完成，本機資料仍保留。' });
    } finally {
      setBusy(false);
    }
  };
  return <section className={inline ? undefined : 'console-card'} aria-label="雲端清單還原">
    {!!rows.length && <>
      <p>{inline ? `雲端有 ${rows.length} 份清單，載入？` : `雲端有 ${rows.length} 份清單尚未在此裝置：${rows.map(cloudRowName).join('、')}`}</p>
      {inline && <p>{rows.map(cloudRowName).join('、')}</p>}
      {inline && <p>載入只會新增本機缺少的清單，不覆蓋現有資料。</p>}
      <div className="console-actions">
        <button type="button" className="primary-button" disabled={busy} onClick={() => void restore()}>{inline ? '載入雲端清單' : '全部還原'}</button>
        {!inline && <button type="button" className="ghost-button" disabled={busy} onClick={dismiss}>稍後</button>}
      </div>
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}
