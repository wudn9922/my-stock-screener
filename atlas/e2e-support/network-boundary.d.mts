import type { BrowserContext, BrowserContextOptions, Page, Route } from '@playwright/test';

export function networkBoundary(): Promise<{
  proxy: NonNullable<BrowserContextOptions['proxy']>;
  register(context: BrowserContext): Promise<void>;
  registerHttpsFixture(
    target: Pick<BrowserContext | Page, 'route'>,
    origin: string,
    matches: (url: URL) => boolean,
    respond: (url: URL) => 'abort' | Parameters<Route['fulfill']>[0] | Promise<'abort' | Parameters<Route['fulfill']>[0]>,
  ): Promise<void>;
  assertClean(): void;
  close(): Promise<void>;
}>;
