import { test } from 'node:test';
import assert from 'node:assert/strict';
import { canonicalDuration, canonicalMoney, canonicalValue } from '../src/lib/canonical.ts';
test('AUD uses decimal half-up rounding without binary floating point', () => {
  for (const [input, output] of [['0', '0.00'], ['$1,234.565', '1234.57'], ['1.005', '1.01'], ['0006.999', '7.00'], [' 20.004 ', '20.00']])
    assert.equal(canonicalMoney(input), output);
});
test('negative, nonfinite, overflowing and ambiguous grouped amounts are rejected', () => {
  for (const value of ['-1', 'NaN', 'Infinity', '1e5', '1,,2', '12,34', '', '10000000000']) assert.throws(() => canonicalMoney(value), /invalid_money/);
});
test('wire values require ISO dates and exact supported rent periods', () => {
  assert.equal(canonicalValue('date', '2024-02-29'), '2024-02-29');
  assert.throws(() => canonicalValue('date', '29/02/2024'), /invalid_date/);
  assert.equal(canonicalValue('enum', 'calendar_month'), 'calendar_month');
  assert.throws(() => canonicalValue('enum', 'monthly'), /invalid_period/);
});
test('durations match contracts.types.canonical_duration', () => {
  for (const [input, output] of [['6 weeks', '6 weeks'], ['6 week', '6 weeks'], ['1 months', '1 month'], [' 30 Days ', '30 days'], ['0 days', '0 days'], ['12months', '12 months']])
    assert.equal(canonicalDuration(input), output);
  for (const value of ['six weeks', 'quarterly', '6', '1.5 months', '-1 days', '6 fortnights'])
    assert.throws(() => canonicalDuration(value), /invalid_duration/);
  assert.equal(canonicalValue('duration', '90 day'), '90 days');
});
test('enum fields accept only their own options', () => {
  assert.equal(canonicalValue('enum', 'not_lodged', ['lodged', 'not_lodged']), 'not_lodged');
  assert.throws(() => canonicalValue('enum', 'week', ['lodged', 'not_lodged']), /invalid_period/);
});
