import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { PDFDocument } from 'pdf-lib';

test.use({ locale: 'zh-CN' });
test.skip(process.env.LATCH_TEST_LIVE_BUILD === '1', 'These tests use the mock build.');

test('English file controls work with a Chinese browser locale and keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en-AU');
  await expect(page.locator('html')).toHaveAttribute('translate', 'no');
  await expect(page.locator('.locale-switch')).toHaveCount(0);
  await expect(page.locator('#lease-file')).toBeHidden();
  await expect(page.locator('#lease-camera')).toBeHidden();
  await expect(page.getByText('No files selected', { exact: true })).toBeVisible();
  await expect(page.getByText('No photos selected', { exact: true })).toBeVisible();
  expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
  const choose = page.getByRole('button', { name: 'Choose a PDF, Word file or photos', exact: true });
  await choose.focus();
  const [picker] = await Promise.all([page.waitForEvent('filechooser'), choose.press('Enter')]);
  expect(picker.isMultiple()).toBe(true);
  const pdf = await PDFDocument.create(); pdf.addPage();
  const file = { name: 'synthetic-test-lease.pdf', mimeType: 'application/pdf', buffer: Buffer.from(await pdf.save()) };
  await picker.setFiles(file);
  await expect(page.getByText('1 file selected', { exact: true })).toBeVisible();
  await expect(page.getByText(file.name, { exact: false })).toBeVisible();
  // Opening a picker without selecting anything keeps the current selection.
  const [emptyPicker] = await Promise.all([page.waitForEvent('filechooser'), choose.click()]);
  await emptyPicker.setFiles([]);
  await expect(page.getByText('1 file selected', { exact: true })).toBeVisible();
  const [samePicker] = await Promise.all([page.waitForEvent('filechooser'), choose.click()]);
  await samePicker.setFiles(file);
  await expect(page.getByText('1 file selected', { exact: true })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  const reportRequest = page.waitForRequest(request => request.method() === 'GET' && request.url().includes('/v1/reports/'));
  await page.getByRole('button', { name: 'Check my lease' }).click();
  expect(new URL((await reportRequest).url()).searchParams.get('locale')).toBe('en');
  await expect(page.getByRole('button', { name: 'Delete my data' })).toBeVisible();
  expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
});

test('English camera control retains capture and supports repeated photo selection', async ({ page }) => {
  await page.goto('/');
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 80; canvas.height = 100;
    const context = canvas.getContext('2d')!; context.fillStyle = '#fff'; context.fillRect(0, 0, 80, 100);
    return canvas.toDataURL('image/png').split(',')[1];
  });
  const photo = { name: 'synthetic-page.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') };
  const camera = page.getByRole('button', { name: 'Take photos', exact: true });
  await camera.focus();
  const [picker] = await Promise.all([page.waitForEvent('filechooser'), camera.press('Space')]);
  expect(await picker.element().getAttribute('capture')).toBe('environment');
  await picker.setFiles(photo);
  await expect(page.getByText('1 photo selected', { exact: true })).toBeVisible();
  const [nextPicker] = await Promise.all([page.waitForEvent('filechooser'), camera.click()]);
  await nextPicker.setFiles(photo);
  await expect(page.getByText('2 photos selected', { exact: true })).toBeVisible();
  await expect(page.getByText('2 files selected', { exact: true })).toBeVisible();
  expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page).toHaveURL(/\/report\//);
});

test('a report declaring another language produces an English recovery message', async ({ page }) => {
  await page.addInitScript(() => {
    const nativeFetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await nativeFetch(...args);
      const input = args[0], url = input instanceof Request ? input.url : String(input);
      if (url.includes('/v1/reports/') && response.ok) {
        const report = await response.json();
        return new Response(JSON.stringify({ ...report, locale: 'zh-Hans' }), {
          status: response.status, headers: response.headers,
        });
      }
      return response;
    };
  });
  await page.goto('/');
  const pdf = await PDFDocument.create(); pdf.addPage();
  await page.locator('#lease-file').setInputFiles({ name: 'synthetic.pdf', mimeType: 'application/pdf', buffer: Buffer.from(await pdf.save()) });
  await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page.locator('main').getByRole('alert')).toContainText('An English report is unavailable. Please try again.');
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
});
