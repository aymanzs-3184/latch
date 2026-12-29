import assert from 'node:assert/strict';
import test from 'node:test';
import { comparisonFile, comparisonType, comparisonError } from '../src/lib/comparison.ts';

test('comparison accepts explicit supported formats and rejects empty and oversized files', () => {
  assert.equal(comparisonType({ name: 'LEASE.DOCX', size: 100 }), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
  assert.equal(comparisonType({ name: 'lease.pdf', size: 100 }), 'application/pdf');
  for (const file of [{ name: 'lease.exe', size: 100 }, { name: 'lease.pdf', size: 0 }, { name: 'lease.pdf', size: 10 * 1024 * 1024 + 1 }]) {
    assert.throws(() => comparisonType(file));
  }
});
test('comparison request preserves file bytes without storing them', async () => {
  const bytes = new Uint8Array([0, 255, 128, 3, 11, 49]);
  const file = new File([bytes], 'synthetic.pdf', { type: 'application/pdf' });
  const result = await comparisonFile(file, new AbortController().signal);
  assert.deepEqual(new Uint8Array(Buffer.from(result.data_base64, 'base64')), bytes);
  assert.equal(result.filename, 'synthetic.pdf');
});
test('cancelled file preparation does not create a request', async () => {
  const controller = new AbortController(); controller.abort();
  await assert.rejects(() => comparisonFile(new File(['test'], 'lease.pdf'), controller.signal), { name: 'AbortError' });
});
test('comparison errors give an actionable format or setup message', () => {
  assert.match(comparisonError('comparison_converter_unavailable'), /PDF/);
  assert.match(comparisonError('comparison_model_unavailable'), /not ready/);
  assert.match(comparisonError('anything'), /try again/);
});
test('risk copy covers every direction and counts only present levels', async () => {
  const { riskDirectionCopy, severityCountText, groupRiskChanges } = await import('../src/lib/comparison.ts');
  assert.equal(riskDirectionCopy.improved.label, 'Good change');
  assert.equal(riskDirectionCopy.worsened.label, 'Bad change');
  for (const copy of Object.values(riskDirectionCopy)) assert.doesNotMatch(copy.text, /\b(illegal|unlawful|safe|guarantee)\b/i);
  assert.equal(severityCountText({ high: 1, medium: 0, low: 2 }), '1 high, 2 low');
  assert.equal(severityCountText({ high: 0, medium: 0, low: 0 }), 'none');
  const item = kind => ({ kind, reason: 'rule_assessed', origin: 'rule' });
  assert.deepEqual(groupRiskChanges([item('removed'), item('removed'), item('remaining')]).map(([kind, list]) => [kind, list.length]), [['removed', 2], ['remaining', 1]]);
});
