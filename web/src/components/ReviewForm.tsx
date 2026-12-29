'use client';
import { useEffect, useState, type FormEvent } from 'react';
import { ErrorState, errorText } from './AppFrame';
import { FieldReview, type FieldAnswer } from './FieldReview';
import { api } from '@/lib/api/client';
import type { components } from '@/lib/api/schema';
import { flowMessages } from '@/lib/flow-messages';
import { canonicalValue } from '@/lib/canonical';
import { australianDate, displayDate } from '@/lib/timeline';

/** The student's check of low-confidence values for one job; calls onDone once answers are accepted. */
export function ReviewForm({ jobId, onDone }: { jobId: string; onDone: () => void }) {
  const t = flowMessages;
  const [review, setReview] = useState<components['schemas']['ReviewView'] | null>(null);
  const [answers, setAnswers] = useState<Record<string, FieldAnswer>>({});
  const [error, setError] = useState<unknown>(null), [formError, setFormError] = useState(''), [busy, setBusy] = useState(false), [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api.review(jobId, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setReview(value); setError(null); setAnswers(Object.fromEntries(value.fields.map(field => [field.name, { value: field.kind === 'date' ? displayDate(field.proposed_value ?? '') : field.proposed_value ?? '', confirmed: false, unknown: false }])));
    }).catch(error => { if (!controller.signal.aborted) setError(error); });
    return () => controller.abort();
  }, [jobId, attempt]);
  const submit = async (event: FormEvent) => {
    event.preventDefault(); if (!review) return;
    const clean: components['schemas']['AnswersRequest']['answers'] = {};
    try {
      for (const field of review.fields) {
        const answer = answers[field.name];
        if (!answer?.confirmed) { setFormError(t.allConfirmed); return; }
        if (field.name === 'agreement_date' && (!answer.value || answer.unknown)) { setFormError(t.required); return; }
        clean[field.name] = answer.unknown ? null : canonicalValue(field.kind, field.kind === 'date' ? australianDate(answer.value) : answer.value, field.options ?? undefined);
      }
      setBusy(true); setFormError(''); await api.answers(jobId, clean); onDone();
    } catch (error) { setFormError(errorText(error)); setBusy(false); }
  };
  return error ? <ErrorState error={error} retry={() => setAttempt(n => n + 1)}/> : !review ? <p role="status">{t.loading}</p> :
    <form className="review-form" onSubmit={submit}><fieldset disabled={busy}><legend className="sr-only">{t.reviewTitle}</legend>{review.fields.map(field => <FieldReview key={field.name} field={field} answer={answers[field.name]} onChange={answer => { setAnswers(value => ({ ...value, [field.name]: answer })); setFormError(''); }}/>)}</fieldset>
      {formError && <p className="form-error" role="alert">{formError}</p>}<button type="submit" disabled={busy} className="primary-button">{busy ? t.save : t.continue}</button>
    </form>;
}
