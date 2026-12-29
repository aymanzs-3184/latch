import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
test.skip(process.env.LATCH_TEST_LIVE_BUILD === '1', 'Preview is checked with the mock build.');
for (const width of [390, 360, 1280]) {
  test(`English dates and report work at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const writes: string[] = [];
    page.on('request', request => { if (request.method() !== 'GET') writes.push(request.url()); });
    await page.goto('/preview');
    await expect(page.getByText('Design preview · sample data only')).toBeVisible();
    await expect(page.locator('#bond_paid_date')).toHaveAttribute('placeholder', 'DD/MM/YYYY');
    await page.getByLabel('When did you pay the bond?', { exact: true }).fill('01/03/2024');
    await page.getByLabel('Date on your RTBA bond receipt?', { exact: true }).fill('12/03/2024');
    await page.getByRole('button', { name: "I'm not sure: Date on your RTBA bond receipt?", exact: true }).click();
    await expect(page.locator('#bond_lodged_date')).toHaveValue('');
    await page.locator('#bond_lodged_date').fill('12/03/2024');
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.getByRole('button', { name: 'View a sample report' }).click();
    await expect(page.getByRole('heading', { name: 'Your report, explained' })).toBeFocused();
    await expect(page.getByText('Automatically checked against the legislation; not reviewed by a lawyer.', { exact: false })).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en-AU');
    await expect(page.locator('.locale-switch')).toHaveCount(0);
    await expect(page.locator('.report-item').nth(0).getByText('High risk', { exact: true })).toBeVisible();
    await expect(page.locator('.report-item').nth(1).getByText('Medium risk', { exact: true })).toBeVisible();
    expect(await page.locator('body').innerText()).not.toMatch(/\p{Script=Han}/u);
    await expect(page.locator('#bond_paid_date')).toHaveValue('01/03/2024');
    await expect(page.locator('#bond_lodged_date')).toHaveValue('12/03/2024');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.screenshot({ path: `test-results/preview-${width}-en.png`, fullPage: true });
    await page.reload(); await expect(page.locator('#bond_lodged_date')).toHaveValue('');
    expect(writes).toEqual([]);
  });
}
