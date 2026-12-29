import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import report from '../../src/mocks/fixtures/report_en.json' with { type: 'json' };

test.skip(process.env.LATCH_TEST_LIVE_BUILD !== '1', 'Uses intercepted API responses in the live build.');

const ids = {
  old: { document: '00000000-0000-4000-8000-0000000000a1', job: '00000000-0000-4000-8000-0000000000b1', det: '00000000-0000-4000-8000-0000000000c1' },
  new: { document: '00000000-0000-4000-8000-0000000000a2', job: '00000000-0000-4000-8000-0000000000b2', det: '00000000-0000-4000-8000-0000000000c2' },
};
const bondItem = { ...report.items[0], flag_id: 'rule:vic.bond.maximum@3', severity: 'high', outcome: 'breach' };
const cleaningItem = { ...report.items[1], flag_id: 'clause:c0004', severity: 'medium', outcome: 'review', title: 'Professional cleaning required when you leave', quoted_clause: 'The renter must pay for professional carpet cleaning.' };
const entryItem = { ...report.items[1], flag_id: 'clause:c0006', severity: 'high', outcome: 'review', title: 'Entry without notice', quoted_clause: 'The rental provider may enter at any time.' };
const oldReport = { ...report, document_id: ids.old.document, items: [bondItem, cleaningItem] };
const newReport = { ...report, document_id: ids.new.document, items: [entryItem, cleaningItem], headline: 'Updated lease headline' };
const risk = {
  direction: 'mixed',
  removed: { high: 1, medium: 0, low: 0 },
  added: { high: 1, medium: 0, low: 0 },
  changes: [
    { kind: 'removed', reason: 'rule_assessed', origin: 'rule', old: bondItem, new: null },
    { kind: 'added', reason: 'clause_added', origin: 'clause', old: null, new: entryItem },
    { kind: 'remaining', reason: 'same_wording', origin: 'clause', old: cleaningItem, new: cleaningItem },
  ],
  old_report: oldReport,
  new_report: newReport,
};

async function intercept(page: Page) {
  const calls: string[] = [];
  let created = 0, answered = false;
  await page.route('**/api/v1/comparisons', route => route.fulfill({ json: {
    old: { filename: 'old.pdf', pages: 1, sections: 1, ocr_pages: [] }, new: { filename: 'updated.pdf', pages: 1, sections: 1, ocr_pages: [] },
    changes: [], counts: { added: 0, removed: 0, modified: 0, unchanged: 1 }, warnings: [], matching_method: 'local-semantic',
    model_revision: 'test', extracted_text_changed: false, old_text_spans: [], new_text_spans: [] } }));
  await page.route('**/__upload/**', route => { calls.push(`PUT ${new URL(route.request().url()).pathname}`); return route.fulfill({ status: 200 }); });
  await page.route('**/api/v1/documents', route => {
    const side = created++ === 0 ? 'old' : 'new';
    calls.push(`create ${side}`);
    return route.fulfill({ status: 201, json: { document_id: ids[side].document, upload: { url: `/__upload/${side}`, method: 'PUT', headers: { 'Content-Type': 'application/pdf' }, expires_at: '2030-01-01T00:00:00Z' } } });
  });
  await page.route('**/api/v1/documents/*', route => {
    if (route.request().method() !== 'DELETE') return route.fallback();
    calls.push(`delete ${route.request().url().split('/').pop()}`);
    return route.fulfill({ status: 204 });
  });
  await page.route('**/api/v1/documents/*/checks', route => {
    const side = route.request().url().includes(ids.old.document) ? 'old' : 'new';
    calls.push(`check ${side}`);
    return route.fulfill({ status: 202, json: { job_id: ids[side].job, document_id: ids[side].document, status: 'queued', stage: 'render', poll_after_ms: 50 } });
  });
  await page.route('**/api/v1/jobs/**', route => {
    const url = route.request().url(), side = url.includes(ids.old.job) ? 'old' : 'new';
    if (url.endsWith('/review')) return route.fulfill({ json: { job_id: ids.old.job, fields: [
      { name: 'bond_amount', kind: 'money', proposed_value: '3000.00', confidence: 0.6, page_image_url: null, bbox: null, options: null }] } });
    if (url.endsWith('/answers')) { answered = true; calls.push(`answers ${route.request().postData()}`); return route.fulfill({ status: 202, json: { job_id: ids.old.job, document_id: ids.old.document, status: 'queued', stage: 'gate', poll_after_ms: 50 } }); }
    const waiting = side === 'old' && !answered;
    return route.fulfill({ json: { job_id: ids[side].job, document_id: ids[side].document, status: waiting ? 'needs_input' : 'succeeded', stage: waiting ? 'gate' : 'done', determination_id: waiting ? null : ids[side].det, poll_after_ms: 0 } });
  });
  await page.route(/\/api\/v1\/comparisons\/risk\?/, route => {
    const url = new URL(route.request().url());
    calls.push(`risk ${url.searchParams.get('old')} ${url.searchParams.get('new')}`);
    return route.fulfill({ json: risk });
  });
  return calls;
}

async function choose(page: Page) {
  const buffer = Buffer.from('%PDF-1.4 synthetic');
  await page.locator('#compare-old').setInputFiles({ name: 'old.pdf', mimeType: 'application/pdf', buffer });
  await page.locator('#compare-new').setInputFiles({ name: 'updated.pdf', mimeType: 'application/pdf', buffer });
}

for (const width of [390, 1280]) {
  test(`both versions are checked and the change in risk is explained at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
    const calls = await intercept(page);
    await page.goto('/compare');
    await choose(page);
    await expect(page.getByLabel('Also check both versions', { exact: false })).toBeChecked();
    await expect(page.locator('.compare-privacy')).toContainText('outside Australia');
    await page.getByRole('button', { name: 'Compare leases' }).click();

    await expect(page.getByRole('heading', { name: 'A quick check from you: Old lease' })).toBeVisible();
    await page.getByLabel('This is correct').check();
    await page.getByRole('button', { name: 'Confirm and continue' }).click();

    await expect(page.getByText('Mixed change', { exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'The update removes some risk and adds some' })).toBeVisible();
    const counts = page.locator('.risk-change-counts');
    await expect(counts).toContainText('Risk averted by the update');
    await expect(counts.locator('dd')).toHaveText(['1 high', '1 high']);
    await expect(page.getByRole('heading', { name: 'Risk removed by the update (1)' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'New risk in the update (1)' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Still in the updated lease (1)' })).toBeVisible();
    await expect(page.locator('.risk-change-card.change-added')).toContainText('This clause is new in the updated lease.');
    await expect(page.getByRole('heading', { name: 'Updated lease: full report' })).toBeVisible();
    await expect(page.locator('.compare-report .report-item')).toHaveCount(2);
    await expect(page.locator('.compare-report')).toContainText('Updated lease headline');
    await page.getByText('Old lease: full report', { exact: true }).click();
    await expect(page.locator('.compare-old-report .report-item')).toHaveCount(2);

    expect(calls.slice(0, 6)).toEqual(['create old', 'PUT /__upload/old', 'check old', 'create new', 'PUT /__upload/new', 'check new']);
    expect(calls).toContain('answers {"answers":{"bond_amount":"3000.00"}}');
    expect(calls).toContain(`risk ${ids.old.det} ${ids.new.det}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.screenshot({ path: `test-results/compare-risk-${width}.png`, fullPage: true });

    await page.getByRole('button', { name: 'Delete both checks' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Delete both checks' }).click();
    await expect(page.getByText('Both lease checks were deleted.')).toBeVisible();
    expect(calls).toEqual(expect.arrayContaining([`delete ${ids.old.document}`, `delete ${ids.new.document}`]));
    expect(errors).toEqual([]);
  });
}

test('unticking the lease check runs the text comparison only', async ({ page }) => {
  const calls = await intercept(page);
  await page.goto('/compare');
  await choose(page);
  await page.getByLabel('Also check both versions', { exact: false }).uncheck();
  await expect(page.locator('.compare-privacy')).not.toContainText('outside Australia');
  await page.getByRole('button', { name: 'Compare leases' }).click();
  await expect(page.getByRole('heading', { name: 'Your comparison' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Lease check of both versions' })).toHaveCount(0);
  expect(calls).toEqual([]);
});

test('a failed version explains why the change cannot be worked out', async ({ page }) => {
  await intercept(page);
  await page.route('**/api/v1/jobs/**', route => {
    const old = route.request().url().includes(ids.old.job);
    return route.fulfill({ json: { job_id: old ? ids.old.job : ids.new.job, document_id: old ? ids.old.document : ids.new.document,
      status: old ? 'failed' : 'succeeded', stage: old ? 'extract' : 'done', determination_id: old ? null : ids.new.det, error_code: old ? 'not_a_lease' : null, poll_after_ms: 0 } });
  });
  await page.goto('/compare');
  await choose(page);
  await page.getByRole('button', { name: 'Compare leases' }).click();
  await expect(page.locator('.compare-check-failed')).toContainText('because the old lease could not be checked');
  await expect(page.getByRole('link', { name: "Open the updated lease's report" })).toHaveAttribute('href', `/report/${ids.new.det}`);
  await expect(page.locator('.compare-check-status')).toContainText('does not look like a rental agreement');
});
