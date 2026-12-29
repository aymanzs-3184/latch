'use client';
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ErrorState, errorText } from './AppFrame';
import { ReportView } from './ReportView';
import { ReviewForm } from './ReviewForm';
import { api } from '@/lib/api/client';
import { flowMessages } from '@/lib/flow-messages';
import { messages } from '@/lib/messages';
import { getRiskLevel } from '@/lib/risk';
import { removeVersionChecks, type StartedChecks, type VersionSide } from '@/lib/compare-checks';
import { groupRiskChanges, riskDirectionCopy, riskKindCopy, riskReasonCopy, severityCountText,
  type RiskChange, type RiskComparison } from '@/lib/comparison';
import { useJob } from '@/lib/use-job';

const sideName: Record<VersionSide, string> = { old: 'Old lease', new: 'Updated lease' };

function RiskPill({ severity }: { severity: unknown }) {
  const level = getRiskLevel(severity);
  return <span className={`status-pill risk-${level ?? 'unavailable'}`}>{level ? messages.risk[level] : messages.riskUnavailable}</span>;
}

function RiskChangeCard({ change }: { change: RiskChange }) {
  const item = change.new ?? change.old;
  if (!item) return null;
  const quoted = change.kind === 'removed' ? change.old?.quoted_clause : (change.new ?? change.old)?.quoted_clause;
  return <article className={`risk-change-card change-${change.kind}`}>
    <div className="item-heading">{change.old && change.new && change.old.severity !== change.new.severity
      ? <><RiskPill severity={change.old.severity}/><span aria-label="changed to">→</span><RiskPill severity={change.new.severity}/></>
      : <RiskPill severity={item.severity}/>}
      <span className="risk-change-origin">{change.origin === 'rule' ? messages.breach : messages.review}</span>
    </div>
    <h5>{item.title}</h5>
    <p>{riskReasonCopy[change.reason]}</p>
    {quoted && <blockquote><span>{change.kind === 'removed' ? 'From the old lease' : 'From the updated lease'}</span>{quoted}</blockquote>}
  </article>;
}

export function RiskChangeSummary({ risk }: { risk: RiskComparison }) {
  const copy = riskDirectionCopy[risk.direction];
  return <>
    <section className={`risk-change risk-change-${risk.direction}`} aria-labelledby="risk-change-title">
      <p className="eyebrow">{copy.label}</p><h3 id="risk-change-title">{copy.title}</h3><p>{copy.text}</p>
      <dl className="risk-change-counts">
        <div><dt>Risk averted by the update</dt><dd>{severityCountText(risk.removed)}</dd></div>
        <div><dt>New risk in the update</dt><dd>{severityCountText(risk.added)}</dd></div>
      </dl>
      <p className="compare-help">This compares Latch&apos;s checks of both versions, item by item. It does not decide whether the updated lease is lawful or safe to sign, and it covers only what each report checked.</p>
    </section>
    {groupRiskChanges(risk.changes).map(([kind, changes]) => <section key={kind} className="risk-change-group" aria-label={riskKindCopy[kind]}>
      <h4>{riskKindCopy[kind]} ({changes.length})</h4>
      <div className="risk-change-cards">{changes.map(change => <RiskChangeCard key={`${change.kind}-${(change.old ?? change.new)?.flag_id}-${change.new?.flag_id ?? ''}`} change={change}/>)}</div>
    </section>)}
  </>;
}

/** Both versions' ordinary lease checks: progress, any review step, then the risk change. */
export function CompareChecks({ checks, onDeleted }: { checks: StartedChecks; onDeleted: () => void }) {
  const t = flowMessages;
  const [attempts, setAttempts] = useState<Record<VersionSide, number>>({ old: 0, new: 0 });
  const oldJob = useJob(checks.old.jobId, attempts.old), newJob = useJob(checks.new.jobId, attempts.new);
  const jobs = { old: oldJob.job, new: newJob.job };
  const [risk, setRisk] = useState<RiskComparison | null>(null), [riskError, setRiskError] = useState<unknown>(null), [riskAttempt, setRiskAttempt] = useState(0);
  const [deleting, setDeleting] = useState(false), [deleteError, setDeleteError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const oldDet = jobs.old?.status === 'succeeded' ? jobs.old.determination_id : null;
  const newDet = jobs.new?.status === 'succeeded' ? jobs.new.determination_id : null;
  useEffect(() => {
    if (!oldDet || !newDet) return;
    const controller = new AbortController();
    api.riskComparison(oldDet, newDet, controller.signal)
      .then(value => { if (!controller.signal.aborted) { setRisk(value); setRiskError(null); } })
      .catch(error => { if (!controller.signal.aborted) setRiskError(error); });
    return () => controller.abort();
  }, [oldDet, newDet, riskAttempt]);
  const reviewSide = (['old', 'new'] as const).find(side => jobs[side]?.status === 'needs_input');
  const failed = (['old', 'new'] as const).filter(side => jobs[side]?.status === 'failed');
  const remove = async () => {
    try { setDeleting(true); setDeleteError(''); await removeVersionChecks(checks); dialog.current?.close(); onDeleted(); }
    catch (error) { setDeleteError(errorText(error)); setDeleting(false); }
  };
  return <section className="compare-checks" aria-labelledby="compare-checks-title">
    <h2 id="compare-checks-title">Lease check of both versions</h2>
    {!risk && <div className="compare-check-status">{(['old', 'new'] as const).map(side => {
      const job = jobs[side], lost = (side === 'old' ? oldJob : newJob).error;
      const text = job?.status === 'failed' ? errorText(new Error(job.error_code ?? 'internal'))
        : job?.status === 'needs_input' ? t.reviewTitle : job?.status === 'succeeded' ? t.done
          : lost instanceof Error && lost.message === 'not_found' ? errorText(lost) : job ? t[job.status === 'queued' ? 'queued' : job.stage] : t.loading;
      return <div key={side} className={`state-card compare-check-card job-${job?.status ?? 'loading'}`}>
        <h3>{sideName[side]}</h3><p aria-live="polite">{text}</p>
      </div>;
    })}</div>}
    {reviewSide && jobs[reviewSide] && <div className="compare-review">
      <h3>{t.reviewTitle}: {sideName[reviewSide]}</h3><p>{t.reviewIntro}</p>
      <ReviewForm key={checks[reviewSide].jobId} jobId={checks[reviewSide].jobId} onDone={() => setAttempts(value => ({ ...value, [reviewSide]: value[reviewSide] + 1 }))}/>
    </div>}
    {failed.length > 0 && <div className="compare-check-failed" role="alert">
      <p>The change in risk cannot be worked out because {failed.length === 2 ? 'neither version' : `the ${sideName[failed[0]].toLowerCase()}`} could not be checked.</p>
      {failed.length === 1 && (failed[0] === 'old' ? newDet : oldDet) && <Link className="back-button" href={`/report/${failed[0] === 'old' ? newDet : oldDet}`}>Open the {failed[0] === 'old' ? 'updated' : 'old'} lease&apos;s report</Link>}
    </div>}
    {riskError ? <ErrorState error={riskError} retry={() => setRiskAttempt(n => n + 1)}/> : null}
    {risk && <>
      <RiskChangeSummary risk={risk}/>
      <section className="compare-report" aria-labelledby="updated-report-title">
        <h3 id="updated-report-title">Updated lease: full report</h3>
        <ReportView report={risk.new_report} label="updated lease"/>
      </section>
      <details className="compare-full compare-old-report"><summary>Old lease: full report</summary><ReportView report={risk.old_report} label="old lease"/></details>
    </>}
    {(risk || failed.length > 0) && <>
      <button className="delete-button" type="button" onClick={() => dialog.current?.showModal()}>Delete both checks</button>
      <dialog ref={dialog} className="delete-dialog" aria-labelledby="delete-both-title" aria-describedby="delete-both-description" onCancel={event => { if (deleting) event.preventDefault(); }}>
        <h2 id="delete-both-title">Delete both checks?</h2><p id="delete-both-description">This removes both uploaded documents and their results.</p>{deleteError && <p role="alert">{deleteError}</p>}
        <div className="action-row"><button type="button" disabled={deleting} className="back-button" onClick={() => dialog.current?.close()}>{t.keep}</button><button type="button" disabled={deleting} className="delete-button" onClick={remove}>{deleting ? t.deleting : 'Delete both checks'}</button></div>
      </dialog>
    </>}
  </section>;
}
