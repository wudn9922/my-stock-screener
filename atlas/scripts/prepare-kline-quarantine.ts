import { createHash } from 'node:crypto';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, readSync, renameSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
/** In a legacy v1 checkout (including the first build before migration), read
 * ONLY the bounded quarantine prefix: never feed the historical events to tsc/Vite. */
export function prepareQuarantine(dir = join(root, 'docs/report'), out = join(root, 'atlas/.inputs/compiled-kline-quarantine.json')) {
  const fd = openSync(join(dir, 'kline-corrections.json'), 'r');
  const buffers: Buffer[] = [];
  let output: string | undefined;
  try {
    let length = 0;
    for (;;) {
      const next = Buffer.alloc(8192);
      const count = readSync(fd, next);
      length += count;
      if (length >= 20_000_000) throw new Error('Oversized K-line quarantine metadata');
      buffers.push(next.subarray(0, count));
      const prefix = Buffer.concat(buffers).toString();
      const start = /,\s*"events"\s*:\s*\[/.exec(prefix);
      if (start) {
        const legacy = JSON.parse(prefix.slice(0, start.index) + '}');
        if (legacy.version !== 1 || !Array.isArray(legacy.quarantined)) throw new Error('Invalid legacy quarantine');
        output = JSON.stringify({ version: 1, quarantined: legacy.quarantined });
        break;
      }
      if (!count) {
        const head = JSON.parse(prefix);
        if (head.version !== 2 || !Array.isArray(head.shards)) throw new Error('Invalid journal manifest');
        const bytes = readFileSync(join(dir, 'kline-quarantine.json'));
        if (createHash('sha256').update(bytes).digest('hex') !== head.quarantineSha256) throw new Error('Quarantine snapshot mismatch');
        const small = JSON.parse(bytes.toString('utf8'));
        if (small.version !== 1 || !Array.isArray(small.quarantined)) throw new Error('Invalid quarantine projection');
        output = bytes.toString('utf8'); break;
      }
    }
  } finally { closeSync(fd); }
  if (!existsSync(out) || readFileSync(out, 'utf8') !== output) {
    mkdirSync(dirname(out), { recursive: true });
    const temp = out + '.' + process.pid + '.tmp';
    writeFileSync(temp, output); renameSync(temp, out);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) prepareQuarantine();
