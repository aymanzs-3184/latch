import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { PDFDocument, StandardFonts } from 'pdf-lib';

test.skip(process.env.LATCH_COMPARE_LIVE !== '1', 'Needs the real local comparison API and pinned model.');

async function pdf(rent = '500', reference = 'OLD123') {
  const doc = await PDFDocument.create(), page = doc.addPage([595, 842]);
  const font = await doc.embedFont(StandardFonts.Helvetica);
  const lines = [
    `Fictional rental agreement - reference ${reference}`,
    '1. Rental provider Alex Example and renter Sam Example',
    `2. Rent is $${rent} per week, payable by bank transfer.`,
    '3. Bond is $2000 and will be lodged with the RTBA.',
    '4. The renter may request written permission to keep a pet.',
  ];
  lines.forEach((line, i) => page.drawText(line, { x: 40, y: 780 - i * 25, size: 11, font }));
  return Buffer.from(await doc.save());
}

for (const width of [390, 1280]) {
  test(`real two-PDF comparison, accessible result and clearing at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByRole('link', { name: 'Compare leases', exact: true }).click();
    await expect(page).toHaveURL(/\/compare$/);
    await page.locator('#compare-old').setInputFiles({ name: 'old.pdf', mimeType: 'application/pdf', buffer: await pdf() });
    await page.locator('#compare-new').setInputFiles({ name: 'updated.pdf', mimeType: 'application/pdf', buffer: await pdf('550', 'NEW456') });
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.getByLabel('Also check both versions', { exact: false }).uncheck();
    await page.getByRole('button', { name: 'Compare leases' }).click();
    await expect(page.getByRole('heading', { name: 'Your comparison' })).toBeVisible({ timeout: 30000 });
    await expect(page.getByRole('heading', { name: 'Modified section' })).toHaveCount(1);
    await expect(page.locator('.compare-change del')).toContainText('500');
    await expect(page.locator('.compare-change ins')).toContainText('550');
    await expect(page.locator('.compare-change')).toHaveCount(1);
    await page.getByLabel('Show unchanged sections').check();
    await expect(page.locator('.compare-change')).toHaveCount(4);
    await page.getByText('Review full extracted text differences', { exact: true }).click();
    await expect(page.getByRole('region', { name: 'Full old text' }).locator('del')).toContainText(['OLD123', '500']);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length }))).toEqual({ local: 0, session: 0 });
    await page.screenshot({ path: `test-results/comparison-${width}.png`, fullPage: true });
    await page.getByRole('button', { name: 'Clear files and results' }).click();
    await expect(page.getByRole('heading', { name: 'Your comparison' })).toHaveCount(0);
    expect(await page.locator('#compare-old').inputValue()).toBe('');
    expect(await page.locator('#compare-new').inputValue()).toBe('');
    expect(errors).toEqual([]);
  });
}

test('identical PDFs do not invent changes and validation stops unsupported files', async ({ page }) => {
  await page.goto('/compare');
  await page.locator('#compare-old').setInputFiles({ name: 'bad.exe', mimeType: 'application/octet-stream', buffer: Buffer.from('synthetic') });
  await expect(page.locator('main').getByRole('alert')).toContainText('Choose a PDF');
  const buffer = await pdf();
  for (const id of ['old', 'new']) await page.locator(`#compare-${id}`).setInputFiles({ name: 'same.pdf', mimeType: 'application/pdf', buffer });
  await page.getByLabel('Also check both versions', { exact: false }).uncheck();
  await page.getByRole('button', { name: 'Compare leases' }).click();
  await expect(page.getByText('No text changes detected.', { exact: false })).toBeVisible({ timeout: 30000 });
  await expect(page.locator('.compare-change')).toHaveCount(0);
});
