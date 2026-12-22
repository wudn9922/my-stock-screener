import { readFile } from 'node:fs/promises';
import { parseSentiment } from '../src/report/sentiment.ts';

const file = process.argv[2] ?? new URL('../src/report/fixtures/sentiment.sample.json', import.meta.url);
try {
  const result = parseSentiment(JSON.parse(await readFile(file, 'utf8')), '', true);
  if (result.status !== 'ok') throw new Error(result.message);
  console.log(`OK: sentiment schema v${result.report.schema_version} (${result.report.kind})`);
} catch (error) {
  console.error(error instanceof Error ? error.message : 'Invalid weekly sentiment data');
  process.exitCode = 1;
}
