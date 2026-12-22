/**
 * Three-way merge of one symbol's drawings by drawing id: this device, the cloud copy, and the digests of
 * the copy they last had in common. Pure functions; DrawingSync owns state and network.
 */

/** Drawing id hash → content digest. Hashes keep the metadata of many symbols small in localStorage. */
export type DrawingDigests = Record<string, string>;

export const serialize = (drawings: unknown[]) => JSON.stringify(drawings);

/** cyrb53: short, stable, not cryptographic. */
function hash(text: string): string {
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36);
}

/** Digest of a whole serialized copy. */
export const digest = (text: string) => `${text.length.toString(36)}-${hash(text)}`;

/**
 * JSON with keys in PostgreSQL jsonb order (length, then alphabetical). The cloud returns drawings in that
 * order, so the same drawing must not look edited after a round trip.
 */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (!value || typeof value !== 'object') return JSON.stringify(value) ?? 'null';
  const entries = Object.entries(value).filter(([, item]) => item !== undefined);
  entries.sort(([a], [b]) => a.length - b.length || (a < b ? -1 : 1));
  return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`).join(',')}}`;
}

const drawingId = (drawing: unknown) => (drawing as { id?: unknown } | null)?.id;

export function drawingDigests(drawings: readonly unknown[]): DrawingDigests {
  return Object.fromEntries(drawings.map((drawing) => [hash(String(drawingId(drawing))), hash(canonical(drawing))]));
}

/** Array order carries no edit: no action reorders drawings. */
export function sameDigests(a: DrawingDigests, b: DrawingDigests) {
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((key) => a[key] === b[key]);
}

/**
 * Digests of the last synced copy, or null when they cannot be trusted; then nothing counts as deleted.
 *
 * - Local drawings that differ although no edit was recorded were stored by another tab or an unfinished
 *   write, so a missing drawing is not a deletion.
 * - Older metadata has only one digest of the whole copy. It still identifies the state when the local
 *   drawings, or the cloud copy behind a newer local edit, are unchanged since then.
 */
export function syncedDigests(
  meta: { editedAt?: number; synced?: string; version?: number; base?: DrawingDigests },
  local: readonly unknown[],
  cloud?: { drawings: readonly unknown[]; updatedAt: number },
): DrawingDigests | null {
  const editedAt = meta.editedAt ?? 0;
  if (meta.base) return editedAt > (meta.version ?? 0) || sameDigests(meta.base, drawingDigests(local)) ? meta.base : null;
  if (!meta.synced) return null;
  const unchanged = (drawings: readonly unknown[]) =>
    meta.synced === digest(JSON.stringify(drawings)) || meta.synced === digest(canonical(drawings));
  if (unchanged(local)) return drawingDigests(local);
  return cloud && editedAt > cloud.updatedAt && unchanged(cloud.drawings) ? drawingDigests(cloud.drawings) : null;
}

export interface MergedDrawings {
  /** Cloud order first, then the drawings only this device has. */
  drawings: unknown[];
  /** Id hashes of the drawings taken from the cloud copy. */
  fromRemote: string[];
  remote: DrawingDigests;
  /** Whether the result differs from the local drawings. */
  changesLocal: boolean;
}

/**
 * - Added on either side: kept.
 * - Deleted on one side: stays deleted if the other side did not edit it, otherwise the edit is kept.
 * - Edited on one side: the edit. Edited on both: this device's if localWins, otherwise the cloud's.
 * - Unknown base (null): nothing counts as deleted, so the result is the union.
 *
 * Returns null for a cloud copy without unique drawing ids.
 */
export function mergeDrawings(
  base: DrawingDigests | null,
  local: readonly unknown[],
  cloud: readonly unknown[],
  localWins: boolean,
): MergedDrawings | null {
  if (cloud.some((drawing) => typeof drawingId(drawing) !== 'string')) return null;
  const mine = drawingDigests(local), remote = drawingDigests(cloud);
  if (Object.keys(remote).length !== cloud.length) return null;
  const mineById = new Map(local.map((drawing) => [hash(String(drawingId(drawing))), drawing]));
  const drawings: unknown[] = [], fromRemote: string[] = [];
  for (const drawing of cloud) {
    const id = hash(String(drawingId(drawing)));
    const unchangedInCloud = base?.[id] === remote[id];
    if (!(id in mine)) {
      if (unchangedInCloud) continue; // deleted here
    } else if (mine[id] !== remote[id] && (unchangedInCloud || (mine[id] !== base?.[id] && localWins))) {
      drawings.push(mineById.get(id));
      continue;
    }
    drawings.push(drawing);
    fromRemote.push(id);
  }
  for (const [id, drawing] of mineById) {
    if (!(id in remote) && (!base || base[id] !== mine[id])) drawings.push(drawing);
  }
  return { drawings, fromRemote, remote, changesLocal: !sameDigests(mine, drawingDigests(drawings)) };
}
