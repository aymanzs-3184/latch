import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cropRegion } from '../src/lib/crop.ts';
test('crop stays in the page at edges and rejects degenerate boxes', () => {
  assert.deepEqual(cropRegion({ x0: 0, y0: 0, x1: 1, y1: 1 }), { left: 0, top: 0, width: 1, height: 1 });
  assert.equal(cropRegion({ x0: 0.5, y0: 0, x1: 0.5, y1: 1 }), null);
  assert.equal(cropRegion({ x0: NaN, y0: 0, x1: 1, y1: 1 }), null);
  const crop = cropRegion({ x0: 0.9, y0: 0.95, x1: 1, y1: 1 });
  assert.equal(crop.left + crop.width, 1); assert.equal(crop.top + crop.height, 1);
});
