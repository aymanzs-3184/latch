'use client';
import { useState } from 'react';
import type { components } from '@/lib/api/schema';
import { flowMessages } from '@/lib/flow-messages';
import { DateInput } from './DateInput';
import { CropView } from './CropView';
export type FieldAnswer = { value: string; confirmed: boolean; unknown: boolean };
export function FieldReview({ field, answer, onChange }: {
  field: components['schemas']['ReviewField']; answer: FieldAnswer; onChange: (answer: FieldAnswer) => void;
}) {
  const t = flowMessages, [imageFailed, setImageFailed] = useState(false);
  const id = `review-${field.name}`;
  return <article className="review-field"><div className="card-heading"><label htmlFor={id}>{t[field.name]}</label><span className="optional-pill">{answer.confirmed ? t.confirmed : t.unconfirmed}</span></div>
    {field.page_image_url && !imageFailed && <>
      {field.bbox && <CropView url={field.page_image_url} bbox={field.bbox} alt={t.checkPage} onError={() => setImageFailed(true)}/>}
      <details open={!field.bbox}><summary>{t.showPage}</summary><div className="page-preview">
      {/* Presigned redacted images cannot be passed through Next's image proxy. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={field.page_image_url} alt={t.checkPage} referrerPolicy="no-referrer" onError={() => setImageFailed(true)}/>
      {field.bbox && <div className="bbox-highlight" aria-hidden="true" style={{ left: `${field.bbox.x0 * 100}%`, top: `${field.bbox.y0 * 100}%`, width: `${(field.bbox.x1 - field.bbox.x0) * 100}%`, height: `${(field.bbox.y1 - field.bbox.y0) * 100}%` }}/>}
    </div></details></>}
    {(!field.bbox || imageFailed) && <p className="field-help">{imageFailed ? t.pageImageError : t.noCrop}</p>}
    {field.kind === 'enum' ? <select id={id} value={answer.value} disabled={answer.unknown} onChange={event => onChange({ value: event.target.value, confirmed: true, unknown: false })}>
      <option value="">—</option>{(field.options ?? []).map(option => <option key={option} value={option}>{t[option as keyof typeof t] ?? option}</option>)}</select> :
      field.kind === 'date' ? <DateInput id={id} value={answer.value} disabled={answer.unknown} required={field.name === 'agreement_date'} onChange={event => onChange({ value: event.target.value, confirmed: true, unknown: false })}/> :
      field.kind === 'duration' ? <input id={id} type="text" placeholder={t.durationHint} value={answer.value} disabled={answer.unknown} onChange={event => onChange({ value: event.target.value, confirmed: true, unknown: false })}/> :
      <input id={id} type="text" inputMode="decimal" value={answer.value} disabled={answer.unknown} onChange={event => onChange({ value: event.target.value, confirmed: true, unknown: false })}/>}
    <label className="checkbox-label"><input type="checkbox" checked={answer.confirmed && !answer.unknown} disabled={answer.unknown} onChange={event => onChange({ ...answer, confirmed: event.target.checked })}/>{t.confirm}</label>
    {field.name !== 'agreement_date' ? <label className="checkbox-label"><input type="checkbox" checked={answer.unknown} onChange={event => onChange({ ...answer, unknown: event.target.checked, confirmed: event.target.checked })}/>{t.unknown}</label> : <p className="field-help">{t.required}</p>}
  </article>;
}
