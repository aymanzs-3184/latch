import { test } from 'node:test';
import assert from 'node:assert/strict';
import { australianDate, displayDate, buildTimelineRequest, canonicalDate, emptyTimeline } from '../src/lib/timeline.ts';
test('all dates may be omitted without invented defaults', () => {
  assert.deepEqual(buildTimelineRequest(emptyTimeline(), false), {});
});
test('payment date and RTBA receipt date remain distinct', () => {
  const draft = { ...emptyTimeline(), bond_paid_date: '01/03/2024', bond_lodged_date: '12/03/2024' };
  assert.deepEqual(buildTimelineRequest(draft, true), { bond_paid_date: '2024-03-01', bond_lodged_date: '2024-03-12' });
  assert.equal(draft.bond_lodged_date, '12/03/2024');
});
test('never silently drop an RTBA date when the API does not support it', () => {
  assert.throws(() => buildTimelineRequest({ ...emptyTimeline(), bond_lodged_date: '12/03/2024' }, false), /unsupported/);
});
test('Australian display dates are unambiguous and convert back to ISO for the API', () => {
  assert.equal(australianDate('04/03/2024'), '2024-03-04');
  assert.equal(displayDate('2024-03-04'), '04/03/2024');
  assert.equal(australianDate('29/02/2024'), '2024-02-29');
  for (const value of ['29/02/2023', '31/04/2024', '03/31/2024', '1/03/2024', '2024-03-01', '01/01/0000'])
    assert.throws(() => australianDate(value), /invalid_date/);
});
test('valid leap days work; impossible or noncanonical dates are rejected', () => {
  assert.equal(canonicalDate('2024-02-29'), '2024-02-29');
  for (const value of ['0000-01-01', '2023-02-29', '2024-02-30', '2024-04-31', '01/03/2024', '2024-1-01', '', '2024-13-01']) assert.throws(() => canonicalDate(value), /invalid_date/);
});
