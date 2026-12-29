import type { components } from './api/schema';
import { canonicalDate } from './timeline.ts';

export function canonicalMoney(input: string): string {
  const displayed = input.trim().replace(/^\$/, '');
  if (displayed.includes(',') && !/^\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(displayed)) throw new Error('invalid_money');
  const raw = displayed.replaceAll(',', '');
  const match = /^(\d+)(?:\.(\d+))?$/.exec(raw);
  if (!match) throw new Error('invalid_money');
  const fraction = (match[2] ?? '').padEnd(3, '0');
  let cents = BigInt(match[1]) * 100n + BigInt(fraction.slice(0, 2));
  if (fraction[2] >= '5') cents++;
  if (cents > 999999999999n) throw new Error('invalid_money');
  return `${cents / 100n}.${String(cents % 100n).padStart(2, '0')}`;
}
// Mirror of contracts.types.canonical_duration: '6 weeks', '1 month' (singular only for 1).
export function canonicalDuration(input: string): string {
  const match = /^(\d+)\s*(day|week|month|year)s?$/.exec(input.trim().toLowerCase());
  if (!match) throw new Error('invalid_duration');
  const number = BigInt(match[1]);
  return `${number} ${match[2]}${number === 1n ? '' : 's'}`;
}
// `options` are the field's allowed enum values; rent_period's are the default.
export function canonicalValue(kind: components['schemas']['FieldKind'], raw: string, options?: readonly string[]): string {
  if (kind === 'money') return canonicalMoney(raw);
  if (kind === 'date') return canonicalDate(raw);
  if (kind === 'duration') return canonicalDuration(raw);
  if (!(options ?? ['week', 'fortnight', 'calendar_month']).includes(raw)) throw new Error('invalid_period');
  return raw;
}
