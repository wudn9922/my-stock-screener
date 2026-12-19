import { useState, useSyncExternalStore } from 'react';
import { accessState, type StorageMode } from '../auth/access';

export const MODE_LABELS: Record<StorageMode, string> = {
  none: '不保存（僅本次瀏覽）',
  device: '只保存在本人裝置',
  cloud: '允許 Supabase 雲端保存',
};

export const maskedAccountKey = (key: string) => `••••${key.slice(-4)}`;
export function copyAccountKey(key: string, clipboard: Pick<Clipboard, 'writeText'> | undefined) {
  return clipboard ? clipboard.writeText(key) : Promise.reject(new Error('Clipboard unavailable'));
}

export function StorageModeNotice() {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const [copy, setCopy] = useState<{ key: string; ok: boolean } | null>(null);
  const [legacyLoadFailed, setLegacyLoadFailed] = useState<number | null>(null);
  const reopenLegacy = () => {
    const epoch = access.epoch;
    void import('../storage/legacyImport').then(({ showLegacyImportAgain }) => {
      if (accessState.getSnapshot().epoch === epoch) return showLegacyImportAgain();
    }).catch(() => {
      if (accessState.getSnapshot().epoch === epoch) setLegacyLoadFailed(epoch);
    });
  };
  const copyKey = (key: string) => {
    void copyAccountKey(key, navigator.clipboard).then(
      () => setCopy({ key, ok: true }),
      () => setCopy({ key, ok: false }),
    );
  };
  return (
    <aside className="console-card" aria-label="目前儲存權限">
      <b>{MODE_LABELS[access.storageMode]}</b>
      <p className="muted">
        {access.storageMode === 'none'
          ? '可以正常操作與畫線，但設定只在本頁記憶體；重新載入後清除，不保存到裝置、Supabase 或 GitHub。'
          : access.storageMode === 'device'
            ? '研究設定、清單與畫線只保存在這個帳號的裝置空間，不會上傳到 Supabase 或 GitHub。'
            : '已獲管理員允許，可使用自己的雲端參數、清單與畫線；不會與其他使用者共用。'}
      </p>
      {access.userId && (
        <p className="muted">
          你的帳號 key：
          <code>{maskedAccountKey(access.userId)}</code>{' '}
          <button className="ghost-button" type="button" aria-label="複製帳號 key" onClick={() => copyKey(access.userId!)}>複製</button>
          {copy && copy.key === access.userId && <span role="status">{copy.ok ? ' 已複製' : ' 無法使用剪貼簿'}</span>}
        </p>
      )}
      {access.error && <p role="status">{access.error}</p>}
      {access.ready && access.userId && (access.storageMode === 'device' || access.storageMode === 'cloud') && (
        legacyLoadFailed === access.epoch ? (
          <div role="alert">
            <p>舊版資料功能載入失敗。請重新載入後再試。</p>
            <button className="ghost-button" type="button" onClick={() => window.location.reload()}>重新載入</button>
          </div>
        ) : (
          <button className="ghost-button" type="button" data-testid="legacy-import-reopen" onClick={reopenLegacy}>
            重新檢查舊版資料
          </button>
        )
      )}
    </aside>
  );
}
