import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PDFDocument, StandardFonts } from 'pdf-lib';
import { buildReportPdf, pdfSafeText, reportPdfName, wrapText } from '../src/lib/report-pdf.ts';

const fixture = JSON.parse(readFileSync(new URL('../src/mocks/fixtures/report_en.json', import.meta.url), 'utf8'));
const date = new Date(2026, 9, 23);

test('the fixture report becomes a titled one-page A4 PDF', async () => {
  const pdf = await PDFDocument.load(await buildReportPdf(fixture, { date }));
  assert.equal(pdf.getPageCount(), 1);
  assert.equal(pdf.getTitle(), 'Lease check report');
  assert.equal(pdf.getSubject(), fixture.headline);
  const { width, height } = pdf.getPage(0).getSize();
  assert.deepEqual([Math.round(width), Math.round(height)], [595, 842]);
});

test('a long report flows onto more pages instead of running off the page', async () => {
  const items = Array.from({ length: 12 }, (_, i) => ({ ...fixture.items[i % 2], flag_id: `f${i}`, body: fixture.items[0].body.repeat(3) }));
  const pdf = await PDFDocument.load(await buildReportPdf({ ...fixture, items }, { date }));
  assert.ok(pdf.getPageCount() > 3, `only ${pdf.getPageCount()} pages`);
});

test('a report with no items, odd characters and unknown severity still renders', async () => {
  const items = [{ ...fixture.items[1], severity: 'urgent', title: 'Fee → 50% ≥ $10 ↗ 租金 ✓', quoted_clause: 'Line one\nLine two\ttabbed' }];
  await buildReportPdf({ ...fixture, items }, { date });
  await buildReportPdf({ ...fixture, items: [], checked: [], not_checked: [] }, { date });
});

test('characters the standard font cannot encode are replaced', () => {
  const supported = new Set([...'abc ->?'].map(c => c.codePointAt(0)));
  assert.equal(pdfSafeText('a→b ↗c', supported), 'a->b c');
  assert.equal(pdfSafeText('a 租', supported), 'a ?');
});

test('wrapped lines fit the width, keep every word, and split over-long words', async () => {
  const font = await (await PDFDocument.create()).embedFont(StandardFonts.Helvetica);
  const text = `${fixture.items[0].body} https://example.org/${'x'.repeat(200)}`;
  const lines = wrapText(text, font, 10, 200);
  for (const line of lines) assert.ok(font.widthOfTextAtSize(line, 10) <= 200, line);
  assert.equal(lines.join('').replace(/\s/g, ''), text.replace(/\s/g, ''));
  assert.deepEqual(wrapText('one\ntwo', font, 10, 200), ['one', 'two']);
});

test('the file name carries the local date', () => {
  assert.equal(reportPdfName(date), 'latch-lease-report-2026-10-23.pdf');
});
