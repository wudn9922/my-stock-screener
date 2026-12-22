import { createClient } from '@supabase/supabase-js';
import { requireAccountKey, resolveAccount } from '../_shared/accountIdentity.ts';
import { verifyLineIdTokenWith } from '../_shared/lineIdToken.ts';
import { adminLineId } from '../_shared/storageAccess.ts';
import { createMonitorHandler } from './handler.ts';

// Reuse existing identity/grant helpers without changing the login endpoints.
Deno.serve(async request => {
  const url = Deno.env.get('SUPABASE_URL'), key = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
  if (!url || !key) return new Response(JSON.stringify({ ok: false, error: '監控訊號服務尚未啟用。' }), {
    status: 503, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
  const deadline = AbortSignal.any([request.signal, AbortSignal.timeout(12_000)]);
  const database = createClient(url, key, {
    auth: { persistSession: false, autoRefreshToken: false },
    global: { fetch: (input, init) => fetch(input, { ...init, signal: deadline }) },
  });
  const verify = (token: string) => verifyLineIdTokenWith(token, {
    channelId: Deno.env.get('LINE_LOGIN_CHANNEL_ID'),
    fetcher: (input, init) => fetch(input, { ...init, signal: init?.signal ? AbortSignal.any([init.signal, deadline]) : deadline }),
  });
  return createMonitorHandler({ database, verifyIdentity: async (token, bearer = false) => requireAccountKey(await resolveAccount(database, { token, bearer }, verify)),
    adminId: adminLineId(Deno.env.get('ADMIN_LINE_USER_ID')) })(request);
});
