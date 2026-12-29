// Live smoke test through the real stack (no mocks): browser -> Next proxy -> API -> worker.
// usage: node scripts/live-smoke.mjs <lease.pdf|jpg> [baseURL] [--answers k=v,...]
// Needs `make dev-up`, `uvicorn latch.api.main:app`, `python -m latch.jobs` and `pnpm dev`.
// Synthetic documents only. Prints each page the flow reaches and the report's text.
import { chromium } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';
import { basename, extname } from 'node:path';

const args = process.argv.slice(2), answersAt = args.indexOf('--answers');
// --answers agreement_date=01/12/2025,increase_interval=6 months: typed into the review step
const answers = answersAt < 0 ? {} : Object.fromEntries((args.splice(answersAt, 2)[1] ?? '').split(',')
  .filter(Boolean).map(pair => [pair.slice(0, pair.indexOf('=')), pair.slice(pair.indexOf('=') + 1)]));
const [file, base = 'http://localhost:3000'] = args.filter(a => !a.startsWith('--'));
if (!file) { console.error('usage: node scripts/live-smoke.mjs <lease> [baseURL]'); process.exit(2); }
const mime = { '.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }[extname(file).toLowerCase()];
const channel = process.env.PLAYWRIGHT_CHANNEL || undefined;
const browser = await chromium.launch({ channel });
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
const failures = [];
page.on('pageerror', e => failures.push(`pageerror: ${e.message}`));
page.on('console', m => { if (m.type() === 'error') failures.push(`console: ${m.text()}`); });
page.on('response', r => { if (r.url().includes('/api/') && r.status() >= 400) failures.push(`${r.status()} ${r.url()}`); });

page.setDefaultNavigationTimeout(180_000); // the dev server compiles on first visit
await page.goto(base);
await page.locator('#lease-file').setInputFiles({ name: basename(file), mimeType: mime, buffer: readFileSync(file) });
await page.locator('#notice_date').fill('01/03/2026');
await page.locator('#bond_paid_date').fill('01/07/2025');
await page.locator('#bond_lodged_date').fill('20/07/2025');
await page.getByRole('button', { name: 'Check my lease' }).click();

const started = Date.now();
for (;;) {
  await page.waitForTimeout(1500);
  const url = page.url();
  if (/\/report\//.test(url)) break;
  if (/\/review\//.test(url)) {
    console.log('review page:', (await page.locator('main').innerText()).slice(0, 1500));
    for (const [name, value] of Object.entries(answers)) {
      const input = page.locator(`#review-${name}`);
      if (await input.count()) await input.fill(value);
    }
    // Confirm every low-confidence field as shown (the student checks each box).
    for (const box of await page.getByRole('checkbox').all()) if (!(await box.isChecked())) await box.check();
    const submit = page.getByRole('button', { name: /continue|confirm|submit|check/i }).first();
    await submit.click();
    await page.waitForTimeout(2000);
  }
  // Only the page's own alerts: Next's route announcer (role=alert, outside main) reads each
  // new page's heading aloud, e.g. "Taking a closer look" after the review step.
  const alert = page.locator('main').getByRole('alert');
  const shown = await alert.count() && await alert.first().isVisible() ? await alert.first().innerText() : '';
  if (shown.trim() || Date.now() - started > 15 * 60_000) {
    console.error(`stopped at ${url}${shown.trim() ? `: ${shown}` : ' (timeout)'}`);
    if (failures.length) console.error('problems:\n' + failures.join('\n'));
    await browser.close(); process.exit(1);
  }
}
await page.getByRole('button', { name: 'Delete my data' }).waitFor({ timeout: 60_000 });
await page.waitForTimeout(1000);
const text = await page.locator('main').innerText();
console.log(`report after ${((Date.now() - started) / 1000).toFixed(1)}s:\n${text}`);
await page.screenshot({ path: process.env.LIVE_SMOKE_SCREENSHOT || 'test-results/live-smoke.png', fullPage: true });
if (process.env.LIVE_SMOKE_DELETE !== '0') {
  await page.getByRole('button', { name: 'Delete my data' }).click();
  const confirm = page.getByRole('dialog').getByRole('button', { name: /delete/i });
  if (await confirm.count()) await confirm.first().click();
  await page.waitForTimeout(2000);
  console.log('after delete:', page.url(), '\n' + (await page.locator('body').innerText()).slice(0, 400));
}
writeFileSync('test-results/live-smoke.txt', text);
await browser.close();
if (failures.length) { console.error('problems:\n' + failures.join('\n')); process.exit(1); }
