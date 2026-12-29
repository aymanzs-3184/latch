import type { components } from './api/schema';
export type Report = components['schemas']['Report'];
export const timelineFields = ['notice_date', 'increase_effective_date', 'bond_paid_date', 'bond_lodged_date'] as const;
export type TimelineField = typeof timelineFields[number];
export type TimelineDraft = Record<TimelineField, string>;
export type TimelineRequest = components['schemas']['TimelineInput'] & {
  /** Proposed 1.1 field: never submit unless the API snapshot advertises it. */
  bond_lodged_date?: string | null;
};
export function emptyTimeline(): TimelineDraft {
  return { notice_date: '', increase_effective_date: '', bond_paid_date: '', bond_lodged_date: '' };
}
export function canonicalDate(raw: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw) || raw.startsWith('0000-')) throw new Error('invalid_date');
  const value = new Date(`${raw}T00:00:00Z`);
  if (!Number.isFinite(value.getTime()) || value.toISOString().slice(0, 10) !== raw)
    throw new Error('invalid_date');
  return raw;
}
/** Convert displayed Australian dates to the ISO wire format; never guess order. */
export function australianDate(raw: string): string {
  const match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(raw);
  if (!match) throw new Error('invalid_date');
  return canonicalDate(`${match[3]}-${match[2]}-${match[1]}`);
}
export function displayDate(iso: string): string {
  if (!iso) return '';
  canonicalDate(iso);
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
}
export function buildTimelineRequest(draft: TimelineDraft, supportsBondLodgedDate: boolean): TimelineRequest {
  if (draft.bond_lodged_date && !supportsBondLodgedDate) throw new Error('bond_lodged_date_unsupported');
  const result: TimelineRequest = {};
  for (const key of timelineFields) if (draft[key]) result[key] = australianDate(draft[key]);
  return result;
}
