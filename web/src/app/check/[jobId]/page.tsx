'use client';
import { use, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { AppFrame, ErrorState } from '@/components/AppFrame';
import { flowMessages } from '@/lib/flow-messages';
import { useJob } from '@/lib/use-job';

export default function CheckPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = use(params), t = flowMessages;
  const [attempt, setAttempt] = useState(0), { job, error } = useJob(jobId, attempt), router = useRouter();
  useEffect(() => {
    if (job?.status === 'needs_input') router.replace(`/review/${jobId}`);
    if (job?.status === 'succeeded' && job.determination_id) router.replace(`/report/${job.determination_id}`);
  }, [job, jobId, router]);
  const stages = ['render', 'redact', 'extract', 'gate', 'classify', 'rules', 'report', 'done'] as const;
  const index = job ? stages.indexOf(job.stage) : -1;
  return <AppFrame><section className="flow-heading"><p className="eyebrow">Latch</p><h1>{t.progressTitle}</h1><p>{t.progressIntro}</p></section>
    {job?.status === 'failed' ? <ErrorState error={new Error(job.error_code ?? 'internal')}/> :
      error instanceof Error && error.message === 'not_found' ? <ErrorState error={error} retry={() => setAttempt(value => value + 1)}/> :
      <section className="state-card"><p className="current-stage" aria-live="polite">{job ? t[job.status === 'queued' ? 'queued' : job.stage] : t.loading}</p>
        <ol className="stage-list">{stages.map((stage, i) => <li key={stage} aria-current={i === index ? 'step' : undefined}><span className={i < index ? 'stage-complete' : ''} aria-hidden="true">{i < index ? '✓' : i + 1}</span>{t[stage]}</li>)}</ol>
        {!!error && <p role="status">{t.retrying}</p>}<Link href="/" className="back-button">{t.newCheck}</Link>
      </section>}
  </AppFrame>;
}
