import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import report from '../../src/mocks/fixtures/report_en.json' with { type: 'json' };

test.skip(process.env.LATCH_TEST_LIVE_BUILD !== '1', 'Uses an intercepted API response in the live build.');
for (const width of [360, 1280]) {
  test(`report displays all risk levels from API severity at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    // Deliberately vary outcomes independently: risk must come from severity.
    const items = [
      { ...report.items[1], flag_id: 'test:high-review', severity: 'high', outcome: 'review' },
      { ...report.items[0], flag_id: 'test:medium-breach', severity: 'medium', outcome: 'breach' },
      { ...report.items[1], flag_id: 'test:low-review', severity: 'low', outcome: 'review' },
    ];
    await page.route('**/api/v1/reports/*', route => route.fulfill({ json: { ...report, summary: 'Three synthetic examples demonstrating risk labels.', items } }));
    await page.goto('/report/00000000-0000-4000-8000-000000000003');
    const cards = page.locator('.report-item');
    await expect(cards).toHaveCount(3);
    for (const [index, label] of ['High risk', 'Medium risk', 'Low risk'].entries()) {
      await expect(cards.nth(index).locator('.status-pill')).toHaveText(label);
      await expect(cards.nth(index).locator('.status-pill')).toBeVisible();
      await expect(cards.nth(index).locator('.next-action')).toBeVisible();
    }
    await expect(page.getByRole('heading', { name: 'How to read risk levels' })).toBeVisible();
    await expect(page.getByText('Low risk does not mean a term is safe or lawful.', { exact: false })).toBeVisible();
    await expect(cards.nth(0)).toContainText('Needs further review');
    await expect(cards.nth(0)).toContainText('This clause needs a closer look. A breach has not been confirmed.');
    await expect(cards.nth(1)).toContainText('Issue found by a rule check');
    await expect(cards.nth(1)).toContainText('Read the explanation, assumptions and reference before deciding what to do.');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.screenshot({ path: `test-results/risk-levels-${width}.png`, fullPage: true });
  });
}


test('missing or unrecognised risk is shown as unavailable, never low', async ({ page }) => {
  const { severity: omittedSeverity, ...withoutSeverity } = report.items[1];
  expect(omittedSeverity).toBe('medium');
  const items = [
    { ...withoutSeverity, flag_id: 'test:missing-risk' },
    { ...report.items[0], flag_id: 'test:unknown-risk', severity: 'urgent' },
  ];
  await page.route('**/api/v1/reports/*', route => route.fulfill({ json: { ...report, items } }));
  await page.goto('/report/00000000-0000-4000-8000-000000000003');
  await expect(page.locator('.report-item .status-pill')).toHaveText(['Risk unavailable', 'Risk unavailable']);
  await expect(page.locator('.report-item .risk-low')).toHaveCount(0);
  await expect(page.locator('.report-item').first().getByRole('heading', { name: report.items[1].title })).toBeVisible();
});

test('a report with no flagged items does not invent a risk rating', async ({ page }) => {
  await page.route('**/api/v1/reports/*', route => route.fulfill({ json: {
    ...report, verdict: 'no_issues_in_scope', headline: 'No issues found within the checks run',
    summary: 'No flagged items in this synthetic report.', items: [],
  } }));
  await page.goto('/report/00000000-0000-4000-8000-000000000003');
  await expect(page.getByRole('heading', { name: 'No issues found within the checks run' })).toBeVisible();
  await expect(page.locator('.report-item')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'How to read risk levels' })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'What was not checked' })).toBeVisible();
});
