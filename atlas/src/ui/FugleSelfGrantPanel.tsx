import { useEffect, useState, type FormEvent } from 'react';
import { ACCOUNT_KEY } from '../auth/accountCredential';
import { settingsApi } from '../cloud/settingsApi';

type Grant = { enabled: boolean; secondaryKey: string | null };

export function FugleSelfGrantPanel({ adminKey }: { adminKey: string }) {
  const [grant, setGrant] = useState<Grant | null>(null);
  const [key, setKey] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    void settingsApi<Grant>('admin.fugle.get').then(
      (result) => { if (current) { setGrant(result); setKey(result.secondaryKey ?? ''); } },
      () => { if (current) setError('尚無法讀取富果授權，未變更任何設定。'); },
    );
    return () => { current = false; };
  }, [adminKey]);
  const candidate = key.trim();
  const save = async (secondaryKey: string | null) => {
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const result = await settingsApi<Grant>('admin.fugle.save', { secondaryKey, confirmedOwnAccount: confirmed });
      setGrant(result);
      setKey(result.secondaryKey ?? '');
      setConfirmed(false);
      setNotice(secondaryKey ? '已授權副帳號。' : '已撤銷副帳號的即時行情。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '未能更新授權。');
    } finally {
      setBusy(false);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (confirmed && candidate !== adminKey && ACCOUNT_KEY.test(candidate)) void save(candidate);
  };
  return <section aria-label="富果副帳號授權">
    <h3>富果即時行情：我的副帳號</h3>
    <p className="muted">只限你本人使用的另一個 Atlas 帳號。共用原本的富果額度，不會授予管理員或雲端儲存權限。</p>
    {grant?.enabled === false && <p role="status">富果副帳號授權尚未啟用。</p>}
    {grant?.enabled && <>
      {grant.secondaryKey && <p className="muted">目前授權：<code style={{ overflowWrap: 'anywhere' }}>{grant.secondaryKey}</code></p>}
      <form className="console-form" onSubmit={submit}>
        <label className="wide">副帳號 key
          <input value={key} onChange={(event) => { setKey(event.target.value); setConfirmed(false); }}
            maxLength={33} required autoComplete="off" spellCheck={false} disabled={busy} placeholder="U… 或 E…" />
        </label>
        <label className="wide"><input type="checkbox" checked={confirmed} disabled={busy}
          onChange={(event) => setConfirmed(event.target.checked)} /> 我確認這是我本人使用的另一個帳號</label>
        <button type="submit" className="primary-button" disabled={busy || !confirmed || candidate === adminKey || !ACCOUNT_KEY.test(candidate)}>
          {grant.secondaryKey && grant.secondaryKey !== candidate ? '改授權給這個副帳號' : '授權副帳號'}
        </button>
        {!!grant.secondaryKey && <button type="button" className="ghost-button" disabled={busy}
          onClick={() => void save(null)}>撤銷富果副帳號</button>}
      </form>
    </>}
    {error && <p role="alert" className="console-message">{error}</p>}
    {notice && <p role="status" className="console-message">{notice}</p>}
  </section>;
}
