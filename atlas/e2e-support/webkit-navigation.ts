type Navigable = {
  goto: (...args: never[]) => Promise<unknown>;
  reload: (...args: never[]) => Promise<unknown>;
};

const INTERNAL_ERROR = 'WebKit encountered an internal error';

/**
 * Linux WebKit now and then aborts a navigation with its own internal error, before the
 * app has loaded. Navigate once more on exactly that message; a second one, a timeout, an
 * HTTP failure or any assertion still fails the test.
 */
export function retryWebKitInternalError(page: Navigable, log: (message: string) => void = console.warn): void {
  for (const method of ['goto', 'reload'] as const) {
    const navigate = page[method].bind(page);
    page[method] = async (...args: never[]) => {
      try {
        return await navigate(...args);
      } catch (error) {
        if (!(error instanceof Error) || !error.message.includes(INTERNAL_ERROR)) throw error;
        log(`page.${method}: ${INTERNAL_ERROR}; navigating once more`);
        return navigate(...args);
      }
    };
  }
}
