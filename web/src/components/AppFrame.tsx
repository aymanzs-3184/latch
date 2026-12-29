'use client';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import type { ReactNode } from 'react';
import { flowMessages, errorText } from '@/lib/flow-messages';
import { MOCKS } from '@/mocks/browser';

export function AppFrame({ children }: { children: ReactNode }) {
  const t = flowMessages, comparing = usePathname().startsWith('/compare');
  return <>
    {MOCKS && <aside className="preview-strip" aria-label={t.demo}>{t.demo}</aside>}
    <header className="site-header"><Link href="/" className="wordmark" aria-label={t.home}><span aria-hidden="true">L</span>latch<span className="wordmark-dot">.</span></Link>
      <nav className="feature-nav" aria-label="Lease tools"><Link href="/" aria-current={!comparing ? 'page' : undefined}>Check a lease</Link><Link href="/compare" aria-current={comparing ? 'page' : undefined}>Compare leases</Link></nav>
    </header><main id="content">{children}</main><footer><span className="footer-logo">latch.</span><Link href="/preview">View sample preview</Link></footer>
  </>;
}
export { errorText };
export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const t = flowMessages;
  return <section className="state-card" role="alert"><h2>{t.errorTitle}</h2><p>{errorText(error)}</p><div className="action-row">{retry && <button className="primary-button" onClick={retry}>{t.retry}</button>}<Link href="/" className="back-button">{t.newCheck}</Link></div></section>;
}
