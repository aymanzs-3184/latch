'use client';
import { use, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { AppFrame, ErrorState, errorText } from '@/components/AppFrame';
import { ReportView } from '@/components/ReportView';
import { api } from '@/lib/api/client';
import type { Report } from '@/lib/timeline';
import { flowMessages } from '@/lib/flow-messages';
import { MOCKS } from '@/mocks/browser';

export default function ReportPage({ params }: { params: Promise<{ determinationId: string }> }) {
  const { determinationId } = use(params), t = flowMessages;
  const [report, setReport] = useState<Report | null>(null), [error, setError] = useState<unknown>(null), [attempt, setAttempt] = useState(0);
  const [deleted, setDeleted] = useState(false), [deleting, setDeleting] = useState(false), [deleteError, setDeleteError] = useState('');
  const [downloading, setDownloading] = useState(false), [downloadError, setDownloadError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (deleted) return;
    const controller = new AbortController(); setReport(null);
    api.report(determinationId, controller.signal).then(value => {
      if (!controller.signal.aborted) { setReport(value); setError(null); }
    }).catch(error => { if (!controller.signal.aborted) setError(error); });
    return () => controller.abort();
  }, [determinationId, attempt, deleted]);
  const remove = async () => {
    if (!report) return;
    try { setDeleting(true); setDeleteError(''); await api.remove(report.document_id); dialog.current?.close(); setReport(null); setDeleted(true); }
    catch (error) { setDeleteError(errorText(error)); }
    finally { setDeleting(false); }
  };
  const download = async () => {
    if (!report) return;
    try {
      setDownloading(true); setDownloadError('');
      // Loaded on demand so pdf-lib stays out of the report page's first load
      const { downloadReportPdf } = await import('@/lib/report-pdf');
      await downloadReportPdf(report, MOCKS);
    } catch { setDownloadError(errorText(new Error('pdf_failed'))); }
    finally { setDownloading(false); }
  };
  return <AppFrame><section className="flow-heading"><h1>{t.reportTitle}</h1></section>
    {deleted ? <section className="state-card" role="status"><h2>{t.deleted}</h2><Link href="/" className="back-button">{t.newCheck}</Link></section> : error ? <ErrorState error={error} retry={() => setAttempt(n => n + 1)}/> : !report ? <p role="status">{t.loading}</p> : <>
      {MOCKS && <p className="sample-notice">{t.demoReport}</p>}<ReportView report={report} sample={MOCKS}/>
      <section className="report-download"><button className="primary-button" disabled={downloading} onClick={download}><span>{downloading ? t.downloading : t.download}</span><span aria-hidden="true">↓</span></button>
        <p>{t.downloadNote}</p>{downloadError && <p role="alert">{downloadError}</p>}</section>
      <button className="delete-button" onClick={() => dialog.current?.showModal()}>{t.delete}</button>
      <dialog ref={dialog} className="delete-dialog" aria-labelledby="delete-title" aria-describedby="delete-description" onCancel={event => { if (deleting) event.preventDefault(); }}>
        <h2 id="delete-title">{t.deleteTitle}</h2><p id="delete-description">{t.deleteText}</p>{deleteError && <p role="alert">{deleteError}</p>}
        <div className="action-row"><button disabled={deleting} className="back-button" onClick={() => dialog.current?.close()}>{t.keep}</button><button disabled={deleting} className="delete-button" onClick={remove}>{deleting ? t.deleting : t.deleteConfirm}</button></div>
      </dialog>
    </>}
  </AppFrame>;
}
