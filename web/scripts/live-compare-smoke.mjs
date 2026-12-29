// Live smoke of Compare + lease check through the real stack (no mocks): browser -> Next proxy
// -> API -> worker, for an old and an updated lease.
// usage: node scripts/live-compare-smoke.mjs <old> <updated> [baseURL] [--answers k=v,...]
// Needs the same services as live-smoke.mjs. Synthetic documents only.
import { chromium } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';
import { basename, extname } from 'node:path';

const args = process.argv.slice(2), answersAt = args.indexOf('--answers');
const answers = answersAt < 0 ? {} : Object.fromEntries((args.splice(answersAt, 2)[1] ?? '').split(',')
  .filter(Boolean).map(pair => [pair.slice(0, pair.indexOf('=')), pair.slice(pair.indexOf('=') + 1)]));
const [oldFile, newFile, base = 'http://localhost:3000'] = args;
if (!oldFile || !newFile) { console.error('usage: node scripts/live-compare-smoke.mjs <old> <updated> [baseURL]'); process.exit(2); }
const mime = file => ({ '.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' })[extname(file).toLowerCase()];
const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || undefined });
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
const failures = [];
page.on('pageerror', e => failures.push(`pageerror: ${e.message}`));
page.on('response', r => { if (r.url().includes('/api/') && r.status() >= 400) failures.push(`${r.status()} ${r.url()}`); });

await page.goto(`${base}/compare`);
for (const [id, file] of [['#compare-old', oldFile], ['#compare-new', newFile]])
  await page.locator(id).setInputFiles({ name: basename(file), mimeType: mime(file), buffer: readFileSync(file) });
await page.getByLabel('Also check both versions', { exact: false }).check();
await page.getByRole('button', { name: 'Compare leases' }).click();

const started = Date.now();
for (;;) {
  await page.waitForTimeout(1500);
  if (await page.locator('.risk-change').count()) break;
  const review = page.locator('.compare-review');
  if (await review.count() && await review.locator('form').count()) {
    console.log((await review.locator('h3').innerText()), '-', (await review.locator('.review-field label[for]').allInnerTexts()).join(', '));
    for (const [name, value] of Object.entries(answers)) {
      const input = review.locator(`#review-${name}`);
      if (await input.count()) await input.fill(value);
    }
    for (const box of await review.getByLabel('This is correct').all()) if (!(await box.isChecked())) await box.check();
    await review.getByRole('button', { name: /confirm/i }).click();
    await page.waitForTimeout(2000);
  }
  const problem = page.locator('main .compare-check-failed, main .form-error, main .state-card[role=alert]');
  if (await problem.count() || Date.now() - started > 15 * 60_000) {
    console.error(await problem.count() ? await problem.first().innerText() : 'timeout');
    if (failures.length) console.error('problems:\n' + failures.join('\n'));
    await browser.close(); process.exit(1);
  }
}
const checks = await page.locator('.compare-checks').innerText();
console.log(`risk comparison after ${((Date.now() - started) / 1000).toFixed(1)}s:\n${checks}`);
writeFileSync('test-results/live-compare-smoke.txt', checks);
await page.screenshot({ path: 'test-results/live-compare-smoke.png', fullPage: true });
if (process.env.LIVE_SMOKE_DELETE !== '0') {
  await page.getByRole('button', { name: 'Delete both checks' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Delete both checks' }).click();
  await page.getByText('Both lease checks were deleted.').waitFor({ timeout: 30_000 });
  console.log('both checks deleted');
}
await browser.close();
if (failures.length) { console.error('problems:\n' + failures.join('\n')); process.exit(1); }
