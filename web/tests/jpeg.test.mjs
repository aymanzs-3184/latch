import { test } from 'node:test';
import assert from 'node:assert/strict';
import { jpegOrientation } from '../src/lib/jpeg.ts';
function exif(orientation, little) {
  const bytes = new Uint8Array(36), data = new DataView(bytes.buffer);
  bytes.set([255, 216, 255, 225, 0, 30, 69, 120, 105, 102, 0, 0]);
  data.setUint16(12, little ? 0x4949 : 0x4d4d); data.setUint16(14, 42, little);
  data.setUint32(16, 8, little); data.setUint16(20, 1, little);
  data.setUint16(22, 0x112, little); data.setUint16(24, 3, little); data.setUint32(26, 1, little);
  data.setUint16(30, orientation, little); bytes.set([255, 217], 34);
  return bytes;
}
test('phone orientation tags are read in both TIFF byte orders', () => {
  for (const little of [true, false]) for (const orientation of [1, 2, 3, 6, 8]) assert.equal(jpegOrientation(exif(orientation, little)), orientation);
  assert.equal(jpegOrientation(new Uint8Array([255, 216, 255, 218, 0, 2])), 1);
});
test('truncated and invalid EXIF metadata safely opts out of byte-preserving embedding', () => {
  assert.equal(jpegOrientation(exif(0, true)), null);
  assert.equal(jpegOrientation(exif(6, true).slice(0, 22)), null);
  assert.equal(jpegOrientation(new Uint8Array([0, 0])), null);
});
