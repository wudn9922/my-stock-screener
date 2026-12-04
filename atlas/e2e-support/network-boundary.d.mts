import type { BrowserContext, BrowserContextOptions } from '@playwright/test';

export function networkBoundary(): Promise<{
  proxy: NonNullable<BrowserContextOptions['proxy']>;
  register(context: BrowserContext): Promise<void>;
  assertClean(): void;
  close(): Promise<void>;
}>;
