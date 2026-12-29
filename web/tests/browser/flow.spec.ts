import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { PDFDocument } from 'pdf-lib';
import { readFile } from 'node:fs/promises';

test.use({ locale: 'zh-CN' });
test.skip(process.env.LATCH_TEST_LIVE_BUILD === '1', 'Mock flow tests require the mock build.');
async function start(page: Page, scenario = 'happy') {
  const pdf = await PDFDocument.create(); pdf.addPage();
  await page.goto('/');
  await page.locator('#lease-file').setInputFiles({ name: 'synthetic-test-lease.pdf', mimeType: 'application/pdf', buffer: Buffer.from(await pdf.save()) });
  await page.getByLabel('Demo path').selectOption(scenario);
}
test('Australian dates, English report and confirmed deletion', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const pageErrors: string[] = []; page.on('pageerror', error => pageErrors.push(error.message));
  await start(page);
  for (const id of ['notice_date', 'increase_effective_date', 'bond_paid_date', 'bond_lodged_date']) {
    await expect(page.locator(`#${id}`)).toHaveAttribute('type', 'text');
    await expect(page.locator(`#${id}`)).toHaveAttribute('placeholder', 'DD/MM/YYYY');
  }
  await page.locator('#notice_date').fill('04/03/2024');
  await page.locator('#bond_paid_date').fill('05/03/2024');
  await page.locator('#bond_lodged_date').fill('12/03/2024');
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  const check = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith('/checks'));
  await page.getByRole('button', { name: 'Check my lease' }).click();
  const body = (await check).postDataJSON();
  expect(body.timeline).toEqual({ notice_date: '2024-03-04', bond_paid_date: '2024-03-05', bond_lodged_date: '2024-03-12' });
  await expect(page).toHaveURL(/\/report\//);
  await expect(page.getByText('Sample report only.', { exact: false })).toBeVisible();
  await expect(page.getByText('Automatically checked against the legislation;', { exact: false })).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en-AU');
  await expect(page.locator('.locale-switch')).toHaveCount(0);
  await expect(page.locator('.report-item .risk-high')).toHaveText('High risk');
  await expect(page.locator('.report-item .risk-medium')).toHaveText('Medium risk');
  expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.screenshot({ path: 'test-results/flow-report-mobile.png', fullPage: true });
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download PDF to send to your agent' }).click();
  expect((await download).suggestedFilename()).toMatch(/^latch-lease-report-\d{4}-\d{2}-\d{2}\.pdf$/);
  const shared = await PDFDocument.load(await readFile(await (await download).path()));
  expect(shared.getTitle()).toBe('Lease check report');
  await page.getByRole('button', { name: 'Delete my data' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.getByRole('button', { name: 'Keep this case' }).click();
  await expect(page.getByRole('dialog')).not.toBeVisible();
  await page.getByRole('button', { name: 'Delete my data' }).click();
  await page.getByRole('button', { name: 'Delete this case', exact: true }).click();
  await expect(page.getByText('This case has been deleted.')).toBeVisible();
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length }))).toEqual({ local: 0, session: 0 });
  expect(pageErrors).toEqual([]);
});
test('review requires confirmation and sends canonical amounts and ISO dates', async ({ page }) => {
  await start(page, 'needs_input'); await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page).toHaveURL(/\/review\//);
  await expect(page.getByLabel('Date the agreement was made', { exact: true })).toHaveValue('01/03/2024');
  await page.getByRole('button', { name: 'Confirm and continue' }).click();
  await expect(page.getByText('Confirm every proposed field,', { exact: false })).toBeVisible();
  await page.getByLabel('Bond amount (AUD)', { exact: true }).fill('$1,234.565');
  await page.getByLabel('Date the agreement was made', { exact: true }).fill('04/03/2024');
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.screenshot({ path: 'test-results/flow-review-desktop.png', fullPage: true });
  const answers = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith('/answers'));
  await page.getByRole('button', { name: 'Confirm and continue' }).click();
  expect((await answers).postDataJSON()).toEqual({ answers: { bond_amount: '1234.57', agreement_date: '2024-03-04' } });
  await expect(page).toHaveURL(/\/report\//);
});
for (const [scenario, text] of [['unreadable_document', 'We could not read this file.'], ['not_a_lease', 'This does not look like a rental agreement.'], ['internal', 'Something went wrong.']]) {
  test(`processing error ${scenario} offers a safe next step`, async ({ page }) => {
    await start(page, scenario); await page.getByRole('button', { name: 'Check my lease' }).click();
    await expect(page.locator('main').getByRole('alert')).toContainText(text);
    await expect(page.getByRole('link', { name: 'Start a new check' })).toBeVisible();
  });
}
test('impossible calendar dates fail before any document is created', async ({ page }) => {
  await start(page); let posts = 0;
  page.on('request', request => { if (request.method() === 'POST') posts++; });
  await page.locator('#notice_date').fill('31/04/2024');
  await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page.locator('main').getByRole('alert')).toHaveText('Enter a valid date in DD/MM/YYYY.'); expect(posts).toBe(0);
});
test('oversized PDF fails locally without uploading', async ({ page }) => {
  await page.goto('/'); let posts = 0;
  page.on('request', request => { if (request.method() === 'POST') posts++; });
  await page.locator('#lease-file').setInputFiles({ name: 'oversize.pdf', mimeType: 'application/pdf', buffer: Buffer.alloc(15 * 1024 * 1024 + 1) });
  await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page.locator('main').getByRole('alert')).toContainText('larger than 15 MB'); expect(posts).toBe(0);
});
test('two photos become a two-page PDF before the upload', async ({ page }) => {
  await page.addInitScript(() => {
    const send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (body) {
      if (body instanceof Blob) void body.arrayBuffer().then(bytes => {
        (window as Window & { testUpload?: number[] }).testUpload = Array.from(new Uint8Array(bytes));
      });
      return send.call(this, body);
    };
  });
  await page.goto('/');
  const png = await page.evaluate(() => { const canvas = document.createElement('canvas'); canvas.width = 180; canvas.height = 240;
    const context = canvas.getContext('2d')!; context.fillStyle = '#fff'; context.fillRect(0, 0, 180, 240); context.fillStyle = '#000'; context.fillText('Synthetic test page', 10, 30); return canvas.toDataURL('image/png').split(',')[1]; });
  await page.locator('#lease-file').setInputFiles([1, 2].map(index => ({ name: `page-${index}.png`, mimeType: 'image/png', buffer: Buffer.from(png, 'base64') })));
  const upload = page.waitForRequest(request => request.method() === 'PUT' && request.url().includes('/mock-upload/'));
  await page.getByRole('button', { name: 'Check my lease' }).click();
  const request = await upload;
  await page.waitForFunction(() => !!(window as Window & { testUpload?: number[] }).testUpload);
  const bytes = await page.evaluate(() => (window as Window & { testUpload?: number[] }).testUpload!);
  const stitched = await PDFDocument.load(new Uint8Array(bytes));
  expect(stitched.getPageCount()).toBe(2); expect(request.headers()['content-type']).toBe('application/pdf');
  await expect(page).toHaveURL(/\/report\//);
});
test('missing cases and unknown routes have usable recovery pages', async ({ page }) => {
  await page.goto('/report/00000000-0000-0000-0000-000000000000');
  await expect(page.locator('main').getByRole('alert')).toContainText('unavailable or has been deleted');
  await page.goto('/a-route-that-does-not-exist');
  await expect(page.getByRole('link', { name: 'Start a new check' })).toBeVisible();
});
