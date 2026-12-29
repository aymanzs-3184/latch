// D26 (APP 8): the upload page must not imply that lease data stays in Australia while the
// default model endpoints process overseas (docs/PRIVACY.md section 6).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const source = readFileSync(new URL('../src/lib/flow-messages.ts', import.meta.url), 'utf8');
const privacy = /privacy: '([^']*)'/.exec(source)?.[1] ?? '';

test('the privacy line discloses overseas model processing', () => {
  assert.match(privacy, /outside Australia/);
  assert.doesNotMatch(privacy, /stays? in Australia|never leaves? Australia/i);
});
