'use client';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { AppFrame, errorText } from './AppFrame';
import { CompareChecks } from './CompareChecks';
import { FilePicker } from './FilePicker';
import { api, ApiError } from '@/lib/api/client';
import { MOCKS } from '@/mocks/browser';
import { removeVersionChecks, startVersionChecks, VersionCheckError, type StartedChecks } from '@/lib/compare-checks';
import { COMPARISON_ACCEPT, comparisonError, comparisonFile, comparisonType,
  type ComparisonChange, type ComparisonResult, type ComparisonSpan } from '@/lib/comparison';

function DiffText({ spans, fallback = '' }: { spans?: readonly ComparisonSpan[]; fallback?: string }) {
  if (!spans?.length) return <p className="compare-text">{fallback}</p>;
  return <p className="compare-text">{spans.map((span, i) => span.kind === 'delete'
    ? <del key={i}>{span.text}</del> : span.kind === 'insert'
      ? <ins key={i}>{span.text}</ins> : <span key={i}>{span.text}</span>)}</p>;
}

function ChangeCard({ change }: { change: ComparisonChange }) {
  return <article className={`compare-change change-${change.kind}`}>
    <header className="compare-change-heading"><h3>{({ added: 'Added section', removed: 'Removed section', modified: 'Modified section', unchanged: 'Unchanged section' })[change.kind]}</h3>
      {change.moved && <span className="compare-moved">Order changed</span>}</header>
    <div className="compare-columns">{(['old', 'new'] as const).map(side => {
      const section = change[side];
      return <section key={side}>
        <h4>{side === 'old' ? 'Old lease' : 'Updated lease'}{section?.page ? ` · Page ${section.page}` : ''}{section?.reference ? ` · Item ${section.reference}` : ''}</h4>
        {section ? <DiffText spans={change[`${side}_spans`]} fallback={section.text}/> : <p className="compare-absent">{side === 'old' ? 'No matching section in the old version.' : 'No matching section in the updated version.'}</p>}
      </section>;
    })}</div>
  </article>;
}

export default function ComparePage() {
  const [old, setOld] = useState<File | null>(null), [updated, setUpdated] = useState<File | null>(null);
  const [result, setResult] = useState<ComparisonResult | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [showUnchanged, setShowUnchanged] = useState(false);
  const [checkBoth, setCheckBoth] = useState(true), [checks, setChecks] = useState<StartedChecks | null>(null);
  const [checksError, setChecksError] = useState(''), [checksDeleted, setChecksDeleted] = useState(false);
  const controller = useRef<AbortController | null>(null), alive = useRef(true);
  const form = useRef<HTMLFormElement>(null), resultHeading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; controller.current?.abort(); }; }, []);
  useEffect(() => { if (result) resultHeading.current?.focus(); }, [result]);
  const select = (side: 'old' | 'new', file: File | undefined) => {
    setResult(null); setError('');
    if (!file) { (side === 'old' ? setOld : setUpdated)(null); return; }
    try { comparisonType(file); (side === 'old' ? setOld : setUpdated)(file); }
    catch (error) { (side === 'old' ? setOld : setUpdated)(null); setError((error as Error).message); }
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault(); if (!old || !updated || busy) return;
    const abort = new AbortController(); controller.current = abort;
    if (checks) void removeVersionChecks(checks).catch(() => {});  // a new comparison replaces the old checks
    setBusy(true); setError(''); setResult(null); setChecks(null); setChecksError(''); setChecksDeleted(false);
    // The text comparison and the two lease checks run side by side; either can fail alone.
    const text = (async () => {
      const [a, b] = await Promise.all([comparisonFile(old, abort.signal), comparisonFile(updated, abort.signal)]);
      return api.compare({ old: a, new: b }, abort.signal);
    })();
    const started = checkBoth ? startVersionChecks({ old, new: updated }, abort.signal) : Promise.resolve(null);
    const [comparison, versions] = await Promise.allSettled([text, started]);
    if (alive.current && !abort.signal.aborted) {
      if (comparison.status === 'fulfilled') { setResult(comparison.value); setShowUnchanged(false); }
      else setError(comparison.reason instanceof ApiError ? comparisonError(comparison.reason.code) : 'We could not reach the comparison service. Please try again.');
      if (versions.status === 'fulfilled') setChecks(versions.value);
      else {
        const reason = versions.reason;
        setChecksError(reason instanceof VersionCheckError
          ? `The ${reason.side === 'old' ? 'old' : 'updated'} lease could not be checked: ${errorText(reason)}` : errorText(reason));
      }
    } else if (versions.status === 'fulfilled' && versions.value) void removeVersionChecks(versions.value).catch(() => {});
    if (alive.current) setBusy(false);
  };
  const clear = () => {
    controller.current?.abort(); if (checks) void removeVersionChecks(checks).catch(() => {});
    setOld(null); setUpdated(null); setResult(null); setError(''); setChecks(null); setChecksError(''); setChecksDeleted(false); form.current?.reset();
  };
  const visible = result?.changes.filter(c => showUnchanged || c.kind !== 'unchanged' || c.moved) ?? [];
  return <AppFrame>
    <section className="compare-intro"><p className="eyebrow">See what changed</p><h1>Compare two leases</h1>
      <p>Upload the original agreement and its updated version. Check changes side by side before you decide what to do next.</p>
    </section>
    <form ref={form} onSubmit={submit} className="compare-form"><fieldset disabled={busy}><legend className="sr-only">Choose the two versions</legend>
      <div className="compare-uploads">{(['old', 'new'] as const).map(side => <div className="compare-upload" key={side}>
        <span className="compare-step" aria-hidden="true">{side === 'old' ? '01' : '02'}</span>
        <h2>{side === 'old' ? 'Old lease' : 'Updated lease'}</h2>
        <p>{side === 'old' ? 'The version you received first.' : 'The version you want to check against it.'}</p>
        <FilePicker id={`compare-${side}`} label={side === 'old' ? 'Choose old lease' : 'Choose updated lease'}
          status={(side === 'old' ? old : updated)?.name ?? 'No file selected'} accept={COMPARISON_ACCEPT} multiple={false}
          onSelect={files => select(side, files[0])}/>
      </div>)}</div>
      <p id="compare-limits" className="compare-help">PDF, Word (.docx), JPG or PNG. Up to 10 MB and 20 pages per file. Clear, selectable text gives the best comparison.</p>
      <label className="compare-toggle compare-check-toggle"><input type="checkbox" checked={checkBoth} onChange={e => setCheckBoth(e.target.checked)}/>Also check both versions against the rules and show whether the update lowers or adds risk</label>
      <p className="compare-privacy">The text comparison needs no account and keeps no document history: files are processed temporarily on the server, without a cloud AI service. Word files also pass through our document converter.{checkBoth ? ' The lease check handles both files like a single lease check: names, contact details and addresses are removed before a model reads them, the model provider may process the redacted pages outside Australia, and both checks are kept in this browser’s case until you delete them. This takes a minute or two.' : ''} Clear your files and results when you finish.</p>
      {MOCKS && <p role="note" className="sample-notice">Comparison needs the live service and is unavailable in this sample preview.</p>}
      <div className="compare-actions"><button className="primary-button" disabled={!old || !updated || busy || MOCKS} type="submit">Compare leases <span aria-hidden="true">↗</span></button>
        <button className="back-button" type="button" disabled={busy || (!old && !updated && !result && !error && !checks && !checksError)} onClick={clear}>Clear files and results</button></div>
    </fieldset>
      {busy && <div className="compare-progress" role="status"><p>Reading both files and matching their sections…</p><button className="back-button" type="button" onClick={() => controller.current?.abort()}>Cancel</button></div>}
      {error && <p className="form-error" role="alert">{error}</p>}
      {checksError && <p className="form-error" role="alert">{checksError}</p>}
    </form>
    {checks && <CompareChecks key={checks.new.jobId} checks={checks} onDeleted={() => { setChecks(null); setChecksDeleted(true); }}/>}
    {checksDeleted && <p className="compare-empty" role="status">Both lease checks were deleted.</p>}
    {result && <section className="compare-results" aria-labelledby="comparison-results">
      <h2 id="comparison-results" ref={resultHeading} tabIndex={-1}>Your comparison</h2>
      <p className="compare-file-summary">{result.old.filename} ({result.old.pages} {result.old.pages === 1 ? 'page' : 'pages'}) → {result.new.filename} ({result.new.pages} {result.new.pages === 1 ? 'page' : 'pages'})</p>
      <p className="compare-help">This shows text changes. It does not decide whether a change is lawful or whether the updated lease is safe to sign.</p>
      <dl className="compare-counts">{(['modified', 'added', 'removed', 'unchanged'] as const).map(kind => <div key={kind}><dt>{kind[0].toUpperCase() + kind.slice(1)}</dt><dd>{result.counts[kind]}</dd></div>)}</dl>
      <aside className="compare-notes" aria-label="How to read this comparison">{result.warnings.map(warning => <p key={warning}>{warning}</p>)}<p>Uncertain matches, including clauses that split or merge, may appear as a removal and an addition.</p><p><del>Struck-through text</del> was removed; <ins>underlined text</ins> was added.</p></aside>
      {!result.extracted_text_changed && <p className="compare-empty" role="status">No text changes detected. Whitespace and some presentation differences are ignored.</p>}
      <label className="compare-toggle"><input type="checkbox" checked={showUnchanged} onChange={e => setShowUnchanged(e.target.checked)}/>Show unchanged sections</label>
      <div className="compare-cards">{visible.map((change, index) => <ChangeCard change={change} key={index}/>)}</div>
      <details className="compare-full"><summary>Review full extracted text differences</summary><p className="compare-help">Includes cover text, headings and other text outside matched clauses. Page layout and image-only content are not compared.</p>
        <div className="compare-columns"><section aria-label="Full old text"><h3>Old lease</h3><DiffText spans={result.old_text_spans}/></section><section aria-label="Full updated text"><h3>Updated lease</h3><DiffText spans={result.new_text_spans}/></section></div>
      </details>
    </section>}
  </AppFrame>;
}
