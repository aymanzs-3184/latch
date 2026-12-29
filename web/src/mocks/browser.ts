export const MOCKS = process.env.NEXT_PUBLIC_API_MOCKS === '1';
let pending: Promise<void> | undefined;
export async function readyMocks(): Promise<void> {
  if (typeof window === 'undefined') return;
  if (!MOCKS) {
    // Never send a real file into a previously installed demo worker on this origin.
    if (navigator.serviceWorker?.controller?.scriptURL.endsWith('/mockServiceWorker.js')) throw new Error('demo_worker_active');
    return;
  }
  pending ??= (async () => {
    const { setupWorker } = await import('msw/browser');
    const { handlers } = await import('./handlers');
    // A final /api/* handler fails closed for every unimplemented API route.
    await setupWorker(...handlers).start({ serviceWorker: { url: '/mockServiceWorker.js' }, quiet: true });
  })();
  try { await pending; }
  catch (error) { pending = undefined; throw error; }
}
