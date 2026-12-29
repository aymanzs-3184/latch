'use client';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { TimelineQuestions } from '@/components/TimelineQuestions';
import { ReportView } from '@/components/ReportView';
import { messages } from '@/lib/messages';
import { buildTimelineRequest, emptyTimeline, type Report } from '@/lib/timeline';
import sampleReport from '@/mocks/fixtures/report_en.json';
export default function Home() {
  const [dates, setDates] = useState(emptyTimeline);
  const [showReport, setShowReport] = useState(false);
  const [error, setError] = useState('');
  const heading = useRef<HTMLHeadingElement>(null);
  const t = messages, report = sampleReport as Report;
  useEffect(() => { if (showReport) heading.current?.focus(); }, [showReport]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    try { buildTimelineRequest(dates, true); setError(''); setShowReport(true); }
    catch { setError(t.invalidDate); }
  };
  return <><aside className="preview-strip" aria-label={t.preview}>{t.preview}</aside>
    <header className="site-header"><Link className="wordmark" href="/" aria-label="Latch home"><span aria-hidden="true">L</span>latch<span className="wordmark-dot">.</span></Link>
    </header>
    <main><section className="intro-section"><div className="intro-copy"><p className="eyebrow">{t.eyebrow}</p><h1>{t.headline}</h1><p>{t.intro}</p><div className="intro-illustration" aria-hidden="true"><div className="paper-sheet"><span/><span/><span/><div className="paper-highlight"/><span/></div><div className="clarity-stamp">✓</div></div></div>
      <form className="timeline-card" onSubmit={submit}><div className="card-heading"><h2>{t.datesTitle}</h2><span className="optional-pill">{t.optional}</span></div><p className="card-intro">{t.datesIntro}</p>
        <TimelineQuestions value={dates} onChange={setDates} supportsBondLodgedDate={true}/>
        {error && <p role="alert" className="form-error">{error}</p>}<button className="primary-button" type="submit">{t.view}<span aria-hidden="true"> →</span></button><p className="preview-help">{t.previewHelp}</p><p className="date-note">{t.dateNote}</p>
      </form></section>
      {showReport && <section className="report-section" aria-label={t.reportTitle}><div className="report-section-header"><h2 ref={heading} tabIndex={-1}>{t.reportTitle}</h2><button type="button" className="back-button" onClick={() => { setShowReport(false); document.getElementById('notice_date')?.focus(); }}>{t.back}</button></div><p className="sample-notice">{t.reportHelp}</p><ReportView report={report} sample/></section>}
    </main><footer><span className="footer-logo">latch.</span><p>{t.footer}</p></footer></>;
}
