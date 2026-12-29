import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const configUrl = new URL('../next.config.ts', import.meta.url).href;
const cwd = fileURLToPath(new URL('../', import.meta.url));

function readConfig(mock) {
  const env = { ...process.env, NODE_ENV: 'production',
    NEXT_PUBLIC_API_MOCKS: mock ? '1' : '0',
    API_ORIGIN: 'https://api.example.invalid',
  };
  delete env.OBJECT_STORE_ORIGINS;
  const script = `const {default: config} = await import(${JSON.stringify(configUrl)});
    console.log(JSON.stringify({rewrites: await config.rewrites(), headers: await config.headers()}));`;
  return JSON.parse(execFileSync(process.execPath,
    ['--experimental-strip-types', '--input-type=module', '-e', script], {
      cwd, encoding: 'utf8', env,
    }));
}

test('hosted demo cannot proxy mock API requests to a backend', () => {
  const config = readConfig(true);
  assert.deepEqual(config.rewrites, []);
  const csp = config.headers.flatMap(rule => rule.headers)
    .find(header => header.key === 'Content-Security-Policy').value;
  assert.ok(csp.includes("connect-src 'self'"));
  assert.ok(!csp.includes('localhost'));
});

test('live build retains the configured same-origin API proxy', () => {
  const config = readConfig(false);
  assert.deepEqual(config.rewrites, [
    { source: '/api/:path*', destination: 'https://api.example.invalid/:path*' },
  ]);
});
