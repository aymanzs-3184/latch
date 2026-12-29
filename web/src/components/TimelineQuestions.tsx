'use client';
import { messages } from '@/lib/messages';
import { DateInput } from './DateInput';
import { timelineFields, type TimelineDraft, type TimelineField } from '@/lib/timeline';
export function TimelineQuestions({ value, onChange, supportsBondLodgedDate }: {
  value: TimelineDraft; onChange: (value: TimelineDraft) => void; supportsBondLodgedDate: boolean;
}) {
  const t = messages;
  const update = (key: TimelineField, raw: string) => onChange({ ...value, [key]: raw });
  return <fieldset className="timeline-fields"><legend className="sr-only">{t.datesTitle}</legend>
    {timelineFields.map((key, index) => {
      const rtba = key === 'bond_lodged_date', unavailable = rtba && !supportsBondLodgedDate;
      return <div className="date-field" key={key}>
        <div className="date-field-heading"><span className="field-number" aria-hidden="true">{String(index + 1).padStart(2, '0')}</span><label htmlFor={key}>{t[key]}</label></div>
        <div className="date-input-row"><DateInput id={key} name={key} value={value[key]} disabled={unavailable} aria-describedby={rtba ? 'rtba-help' : undefined} onChange={e => update(key, e.target.value)}/>
          <button type="button" className="unsure-button" disabled={unavailable || !value[key]} aria-label={`${t.unsure}: ${t[key]}`} onClick={() => update(key, '')}>{t.unsure}</button>
        </div>
        {rtba && <p id="rtba-help" className="field-help">{unavailable ? t.unavailable : t.rtbaHelp}</p>}
      </div>;
    })}
  </fieldset>;
}
