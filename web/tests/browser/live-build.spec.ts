import { test, expect } from '@playwright/test';
import { PDFDocument } from 'pdf-lib';
import report from '../../src/mocks/fixtures/report_en.json' with { type: 'json' };

test.skip(process.env.LATCH_TEST_LIVE_BUILD !== '1', 'Run separately against a non-mock build.');
test('live client uses the contract 1.1 API shape and sends the RTBA receipt date', async ({ page, context }) => {
  const documentId = '00000000-0000-4000-8000-000000000001';
  const jobId = '00000000-0000-4000-8000-000000000002';
  const determinationId = '00000000-0000-4000-8000-000000000003';
  await context.addCookies([{ name: 'latch_case', value: 'synthetic-case-cookie', url: 'http://127.0.0.1:3101' }]);
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    if (path === '/api/v1/documents') {
      expect(request.headers().cookie).toContain('latch_case=synthetic-case-cookie');
      await route.fulfill({ status: 201, json: { document_id: documentId, upload: {
        url: 'http://127.0.0.1:3101/test-store/upload', method: 'PUT', headers: { 'Content-Type': 'application/pdf' }, expires_at: '2099-01-01T00:00:00Z',
      } } });
    } else if (path.endsWith('/checks')) {
      expect(request.postDataJSON()).toEqual({ timeline: { notice_date: '2024-03-04', bond_lodged_date: '2024-03-12' }, locale: 'en' });
      await route.fulfill({ status: 202, json: { job_id: jobId, document_id: documentId, status: 'queued', stage: 'render', poll_after_ms: 100 } });
    } else if (path.startsWith('/api/v1/jobs/')) {
      await route.fulfill({ json: { job_id: jobId, document_id: documentId, status: 'succeeded', stage: 'done', determination_id: determinationId, poll_after_ms: 100 } });
    } else if (path.startsWith('/api/v1/reports/')) {
      await route.fulfill({ json: report, headers: { 'Cache-Control': 'no-store' } });
    } else await route.fulfill({ status: 404, json: { code: 'not_found' } });
  });
  await page.route('**/test-store/upload', route => route.fulfill({ status: 200, body: '' }));
  await page.goto('/');
  await expect(page.getByText('Demo mode', { exact: false })).not.toBeVisible();
  await expect(page.locator('#bond_lodged_date')).toBeEnabled();
  await expect(page.getByLabel('Demo path')).not.toBeVisible();
  const pdf = await PDFDocument.create(); pdf.addPage();
  await page.locator('#lease-file').setInputFiles({ name: 'synthetic.pdf', mimeType: 'application/pdf', buffer: Buffer.from(await pdf.save()) });
  await page.locator('#notice_date').fill('04/03/2024');
  await page.locator('#bond_lodged_date').fill('12/03/2024');
  await page.getByRole('button', { name: 'Check my lease' }).click();
  await expect(page).toHaveURL(/\/report\//);
  await expect(page.getByRole('button', { name: 'Delete my data' })).toBeVisible();
  await expect(page.getByText('Sample report only.', { exact: false })).not.toBeVisible();
});
