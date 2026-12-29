import assert from 'node:assert/strict';
import test from 'node:test';
import { getRiskLevel } from '../src/lib/risk.ts';

test('risk display accepts the three API severity levels', () => {
  for (const level of ['high', 'medium', 'low']) assert.equal(getRiskLevel(level), level);
});

test('missing and unknown severity never silently become low risk', () => {
  for (const value of [undefined, null, '', 'urgent', 'HIGH', 0, {}, '__proto__']) {
    assert.equal(getRiskLevel(value), null);
  }
});
