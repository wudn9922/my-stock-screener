import { useEffect, useRef, useState, type FormEvent } from 'react';
import { sendEmailCode, verifyEmailCode } from './emailAuth';
import type { Session } from '@supabase/supabase-js';

const RESEND_SECONDS = 60;

export function EmailCodeForm({ fixedEmail, onVerified, onCancel }: {
  fixedEmail?: string;
  onVerified(session: Session): Promise<void>;
  onCancel?(): void;
}) {
  const [email, setEmail] = useState(fixedEmail ?? '');
  const [sentTo, setSentTo] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [deadline, setDeadline] = useState(0);
  const [seconds, setSeconds] = useState(0);
  const codeInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!deadline) return;
    const tick = () => setSeconds(Math.max(0, Math.ceil((deadline - Date.now()) / 1000)));
    tick();
    const interval = setInterval(tick, 250);
    return () => clearInterval(interval);
  }, [deadline]);
  useEffect(() => { if (sentTo) codeInput.current?.focus(); }, [sentTo]);

  async function send() {
    const address = (sentTo || email).trim();
    if (!address || busy || Date.now() < deadline) return;
    setBusy(true); setError('');
    try {
      await sendEmailCode(address, !fixedEmail);
      setSentTo(address);
      setCode('');
      setSeconds(RESEND_SECONDS);
      setDeadline(Date.now() + RESEND_SECONDS * 1000);
      // The existing input survives resends, so restore focus explicitly too.
      codeInput.current?.focus();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '無法寄送驗證碼，請稍後再試。');
    } finally { setBusy(false); }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!sentTo) { await send(); return; }
    if (busy || !/^\d{6}$/.test(code)) return;
    setBusy(true); setError('');
    try { await onVerified(await verifyEmailCode(sentTo, code)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '信箱驗證未完成。'); }
    finally { setBusy(false); }
  }

  return <form className="email-code-form" onSubmit={event => void submit(event)} aria-label={fixedEmail ? '重新驗證信箱' : '信箱登入'}>
    {sentTo ? <>
      <p>驗證碼已寄到 {sentTo}。</p>
      <label>六位數驗證碼
        <input ref={codeInput} type="text" inputMode="numeric" autoComplete="one-time-code"
          value={code} readOnly={busy} onChange={event => setCode(event.target.value.replace(/\D/g, '').slice(0, 6))} />
      </label>
      <button type="submit" className="primary-button" disabled={busy || code.length !== 6}>驗證並繼續</button>
      <button type="button" className="ghost-button" disabled={busy || seconds > 0} onClick={() => void send()}>
        {seconds > 0 ? `${seconds} 秒後可重寄` : '重寄驗證碼'}
      </button>
      {!fixedEmail && <button type="button" className="ghost-button" disabled={busy}
        onClick={() => { setSentTo(''); setCode(''); setError(''); }}>更改信箱</button>}
    </> : <>
      <label>信箱
        <input type="email" autoComplete="email" required readOnly={busy || !!fixedEmail}
          value={email} onChange={event => setEmail(event.target.value)} />
      </label>
      <button type="submit" className="primary-button" disabled={busy || seconds > 0}>寄送驗證碼</button>
    </>}
    {error && <p role="alert">{error}</p>}
    {onCancel && <button type="button" className="ghost-button" disabled={busy} onClick={onCancel}>取消重新驗證</button>}
  </form>;
}
