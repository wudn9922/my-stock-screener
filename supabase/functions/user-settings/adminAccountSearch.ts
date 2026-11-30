import { ACCOUNT_KEY_PATTERN } from '../_shared/accountKeys.ts';
import { requireStorageAdmin, StorageAccessError } from '../_shared/storageAccess.ts';

interface SearchDatabase {
  rpc(name: string, parameters: Record<string, unknown>): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}

interface AccountSearchRow {
  account_key: string;
  email: string | null;
}

export async function findStorageAccounts(database: SearchDatabase, accountKey: string, adminId: string, query: unknown) {
  requireStorageAdmin(accountKey, adminId);
  const term = typeof query === 'string' ? query.trim() : '';
  if (!ACCOUNT_KEY_PATTERN.test(term) && (term.length > 254 || !/^[^@\s]+@[^@\s]+$/.test(term)))
    throw new StorageAccessError(400, '請輸入完整信箱或帳號 key。', 'INVALID_ACCOUNT_QUERY');

  const { data, error } = await database.rpc('atlas_admin_find_accounts', { actor_key: accountKey, search_text: term });
  if (error?.code === 'PGRST202' || error?.code === '42883')
    throw new StorageAccessError(503, '帳號搜尋尚未啟用，請先執行 atlas_admin_account_search.sql。', 'ACCOUNT_SEARCH_SCHEMA_REQUIRED');
  if (error || !Array.isArray(data) || data.length > 25)
    throw new StorageAccessError(503, '暫時無法搜尋帳號，請稍後再試。', 'ACCOUNT_SEARCH_UNAVAILABLE');

  return (data as AccountSearchRow[]).map(row => {
    if (!row || typeof row.account_key !== 'string' || !ACCOUNT_KEY_PATTERN.test(row.account_key) || (row.email !== null && typeof row.email !== 'string'))
      throw new StorageAccessError(503, '暫時無法搜尋帳號，請稍後再試。', 'ACCOUNT_SEARCH_UNAVAILABLE');
    return { userId: row.account_key, email: row.email };
  });
}
