'use client';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import { AppFrame, errorText } from './AppFrame';
import { TimelineQuestions } from './TimelineQuestions';
import { FilePicker } from './FilePicker';
import { flowMessages } from '@/lib/flow-messages';
import { api } from '@/lib/api/client';
import { supportsBondLodgedDate } from '@/lib/api/capabilities';
import { buildTimelineRequest, emptyTimeline } from '@/lib/timeline';
import { DOCX, prepareFile } from '@/lib/stitch';
import { uploadFile } from '@/lib/upload';
import { MOCKS } from '@/mocks/browser';

export default function UploadPage() {
  const t = flowMessages, router = useRouter();
  const [files, setFiles] = useState<File[]>([]), [dates, setDates] = useState(emptyTimeline), [scenario, setScenario] = useState('happy');
  const [busy, setBusy] = useState(false), [step, setStep] = useState<'preparing' | 'uploading' | 'checking'>('preparing');
  const [percent, setPercent] = useState(0), [error, setError] = useState('');
  const photoCount = files.filter(file => file.type.startsWith('image/')).length;
  const fileStatus = files.length === 0 ? t.noFiles : files.length === 1 ? t.fileOne : t.fileMany.replace('{count}', String(files.length));
  const photoStatus = photoCount === 0 ? t.noPhotos : photoCount === 1 ? t.photoOne : t.photoMany.replace('{count}', String(photoCount));
  const controller = useRef<AbortController | null>(null), alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; controller.current?.abort(); }; }, []);
  const submit = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return;
    const abort = new AbortController(); controller.current = abort;
    let documentId: string | undefined, completed = false;
    try {
      const timeline = buildTimelineRequest(dates, MOCKS || supportsBondLodgedDate);
      setError(''); setBusy(true); setStep('preparing');
      const file = await prepareFile(files);
      if (abort.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      const document = await api.createDocument({ filename: file.name.slice(0, 200), content_type: file.type as 'application/pdf', size_bytes: file.size }, MOCKS ? scenario : undefined);
      documentId = document.document_id;
      if (abort.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      setStep('uploading'); setPercent(0);
      await uploadFile(file, document.upload, setPercent, abort.signal);
      if (abort.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      setStep('checking'); const job = await api.startCheck(document.document_id, { timeline, locale: 'en' });
      if (abort.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      completed = true; router.push(`/check/${job.job_id}`);
    } catch (error) {
      if (alive.current && !(error instanceof DOMException && error.name === 'AbortError')) setError(errorText(error));
    } finally {
      if (documentId && !completed) await api.remove(documentId).catch(() => {});
      if (alive.current) setBusy(false);
    }
  };
  return <AppFrame><section className="intro-section"><div className="intro-copy"><p className="eyebrow">Latch</p><h1>{t.title}</h1><p>{t.intro}</p><p className="upload-privacy">{t.privacy}</p></div>
    <form className="timeline-card" onSubmit={submit}><fieldset disabled={busy}><legend className="sr-only">{t.upload}</legend>
      <h2>{t.upload}</h2><div className="upload-area"><FilePicker id="lease-file" label={t.choose} status={fileStatus} accept={`application/pdf,${DOCX},.docx,image/jpeg,image/png,image/heic`} onSelect={selected => { setFiles(selected); setError(''); }}/>
        <FilePicker id="lease-camera" label={t.camera} status={photoStatus} accept="image/jpeg,image/png,image/heic" capture="environment" onSelect={selected => { setFiles(old => [...old.filter(file => file.type.startsWith('image/')), ...selected]); setError(''); }}/><p>{t.formats}</p>
      </div>
      {files.length > 0 && <div className="selected-files"><h3>{t.selected}</h3><ul>{files.map((file, index) => <li key={`${index}-${file.name}`}>{file.name} <span>{Math.ceil(file.size / 1024)} KB</span></li>)}</ul></div>}
      <TimelineQuestions value={dates} onChange={setDates} supportsBondLodgedDate={MOCKS || supportsBondLodgedDate}/>
      {MOCKS && <label className="demo-scenario">{t.scenario}<select value={scenario} onChange={event => setScenario(event.target.value)}>{['happy', 'needs_input', 'unreadable_document', 'not_a_lease', 'internal'].map(value => <option key={value} value={value}>{t[value as keyof typeof t]}</option>)}</select></label>}
      <button type="submit" className="primary-button" disabled={!files.length || busy}>{t.start}<span aria-hidden="true"> →</span></button>
    </fieldset>
      {busy && <div className="upload-status" role="status"><p>{t[step]} {step === 'uploading' ? `${percent}%` : ''}</p>{step === 'uploading' && <progress value={percent} max={100} aria-label={t.uploading}/>}<button type="button" className="back-button" onClick={() => controller.current?.abort()}>{t.cancel}</button></div>}
      {error && <p role="alert" className="form-error">{error}</p>}
    </form></section></AppFrame>;
}
