import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DOCX, MAX_BYTES, prepareFile } from '../src/lib/stitch.ts';

test('a Word file is sent as-is for the server to convert', async () => {
  const file = new File(['PK fake docx'], 'lease.docx', { type: DOCX });
  assert.equal(await prepareFile([file]), file);
});

test('a .docx with no browser MIME type gets the Word type', async () => {
  const result = await prepareFile([new File(['PK fake docx'], 'Lease.DOCX', { type: '' })]);
  assert.equal(result.type, DOCX);
  assert.equal(result.name, 'Lease.DOCX');
});

test('an oversized Word file is refused', async () => {
  const big = new File([new Uint8Array(MAX_BYTES + 1)], 'lease.docx', { type: DOCX });
  await assert.rejects(prepareFile([big]), /too_large/);
});

test('a Word file cannot be mixed with photos', async () => {
  const files = [new File(['PK'], 'lease.docx', { type: DOCX }), new File(['x'], 'p.jpg', { type: 'image/jpeg' })];
  await assert.rejects(prepareFile(files), /unsupported_file/);
});
