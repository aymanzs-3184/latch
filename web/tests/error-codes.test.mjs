import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { errors, errorText } from '../src/lib/flow-messages.ts';

const root = new URL('../../', import.meta.url);
const read = path => readFile(new URL(path, root), 'utf8');

// openapi.json declares error responses by description, e.g. "rate_limited (see Retry-After)".
// FastAPI's default 422 ("Validation Error") is answered with `invalid_request` by latch/api/errors.py.
async function openapiCodes() {
  const schema = JSON.parse(await read('latch/api/openapi.json'));
  const codes = new Set();
  for (const operations of Object.values(schema.paths)) {
    for (const operation of Object.values(operations)) {
      for (const [status, response] of Object.entries(operation.responses ?? {})) {
        if (status.startsWith('2')) continue;
        const description = response.description ?? '';
        if (description === 'Validation Error') { codes.add('invalid_request'); continue; }
        const match = /^([a-z][a-z0-9_]*)\b/.exec(description);
        assert.ok(match, `${status} response has no leading error code: ${JSON.stringify(description)}`);
        codes.add(match[1]);
      }
    }
  }
  return codes;
}

async function pythonFiles(dir) {
  const entries = await readdir(new URL(dir, root), { recursive: true, withFileTypes: true });
  return entries.filter(e => e.isFile() && e.name.endsWith('.py') && !e.parentPath.replace(/\\/g, '/').includes('/tests'))
    .map(e => `${e.parentPath}/${e.name}`);
}

// Codes the API and worker can actually send: ApiError(status, "code", ...), problem(status, "code", ...),
// too_many(..., code="..."), Permanent("code") and the jobs ERROR_MAP.
async function sourceCodes() {
  const codes = new Set();
  const patterns = [
    /\bApiError\(\s*\d+\s*,\s*"([a-z_]+)"/g,
    /\bproblem\(\s*\d+\s*,\s*"([a-z_]+)"/g,
    /\bcode\s*(?::\s*str\s*)?=\s*"([a-z_]+)"/g,
    /\bPermanent\(\s*"([a-z_]+)"\s*\)/g,
    /\("permanent",\s*"([a-z_]+)"\)/g,
  ];
  for (const file of [...await pythonFiles('latch/api/'), ...await pythonFiles('latch/jobs/')]) {
    const text = await readFile(file, 'utf8');
    for (const pattern of patterns) for (const m of text.matchAll(pattern)) codes.add(m[1]);
  }
  return codes;
}

async function mockCodes() {
  const text = await readFile(new URL('../src/mocks/handlers.ts', import.meta.url), 'utf8');
  return new Set([...text.matchAll(/problem\(\s*\d+\s*,\s*'([a-z_]+)'\)/g)].map(m => m[1])
    .filter(code => code !== 'unsupported_route')); // only reachable by a web bug, not by a user
}

const hasMessage = code => errorText(new Error(code)) !== errors.internal || code === 'internal';

test('every error code in the OpenAPI snapshot has a message', async () => {
  const codes = await openapiCodes();
  assert.ok(codes.has('rate_limited') && codes.has('over_budget'), [...codes].join(', '));
  for (const code of codes) assert.ok(hasMessage(code), `no message for ${code}`);
});

test('every error code the API and worker raise has a message', async () => {
  const codes = await sourceCodes();
  for (const expected of ['no_case', 'unknown_field', 'invalid_request', 'not_awaiting_input', 'unreadable_document'])
    assert.ok(codes.has(expected), `scan missed ${expected}: ${[...codes].join(', ')}`);
  for (const code of codes) assert.ok(hasMessage(code), `no message for ${code}`);
});

test('every error code the browser mocks return has a message', async () => {
  for (const code of await mockCodes()) assert.ok(hasMessage(code), `no message for ${code}`);
});

test('the rate-limit message is keyed by the code the API sends', () => {
  assert.equal(errorText(new Error('rate_limited')), errors.rate_limited);
  assert.ok(!Object.hasOwn(errors, 'rate_limit'));
});

test('unknown codes and non-errors fall back to the generic message', () => {
  assert.equal(errorText(new Error('something_new')), errors.internal);
  assert.equal(errorText('rate_limited'), errors.internal);
  assert.equal(errorText(new Error('toString')), errors.internal);
});
