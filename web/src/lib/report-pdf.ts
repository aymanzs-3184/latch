import { PDFDocument, StandardFonts, rgb, type PDFFont, type PDFPage, type RGB } from 'pdf-lib';
import { messages } from './messages.ts';
import { getRiskLevel } from './risk.ts';
import type { Report } from './timeline.ts';

// Built in the browser so the report never leaves the device to become a PDF.
const A4: [number, number] = [595.28, 841.89], MARGIN = 50, WIDTH = A4[0] - 2 * MARGIN, BOTTOM = MARGIN + 18;
const ink = rgb(0.11, 0.16, 0.14), muted = rgb(0.36, 0.41, 0.37), accent = rgb(0.11, 0.35, 0.29), rule = rgb(0.83, 0.87, 0.81);
const riskColour: Record<string, RGB> = { high: rgb(0.51, 0.24, 0.16), medium: rgb(0.47, 0.32, 0.11), low: rgb(0.21, 0.36, 0.25) };

// Standard PDF fonts only cover Windows-1252; anything else is swapped or shown as '?'.
const replacements: Record<string, string> = { '→': '->', '↗': '', '≤': '<=', '≥': '>=', '−': '-', '‑': '-', '‐': '-' };
const charsets = new WeakMap<PDFFont, ReadonlySet<number>>();
const charset = (font: PDFFont) => charsets.get(font) ?? charsets.set(font, new Set(font.getCharacterSet())).get(font)!;

/** Replace characters the font cannot encode, so drawing never throws on unexpected input. */
export function pdfSafeText(text: string, supported: ReadonlySet<number>): string {
  let out = '';
  for (const char of text.normalize('NFC')) {
    if (supported.has(char.codePointAt(0)!)) out += char;
    else if (Object.hasOwn(replacements, char)) out += replacements[char];
    else out += /\s/.test(char) ? ' ' : '?';
  }
  return out;
}

/** Break text into lines no wider than `width` points; explicit newlines start a new line. */
export function wrapText(text: string, font: PDFFont, size: number, width: number): string[] {
  const lines: string[] = [], fits = (value: string) => font.widthOfTextAtSize(value, size) <= width;
  for (const paragraph of text.split(/\r?\n/)) {
    let current = '';
    for (const word of pdfSafeText(paragraph, charset(font)).split(/ +/).filter(Boolean)) {
      const candidate = current ? `${current} ${word}` : word;
      if (fits(candidate)) { current = candidate; continue; }
      if (current) lines.push(current);
      current = word;
      // A word wider than the line (a URL, a hash) is broken by character
      while (!fits(current)) {
        let cut = current.length - 1;
        while (cut > 1 && !fits(current.slice(0, cut))) cut--;
        lines.push(current.slice(0, cut)); current = current.slice(cut);
      }
    }
    lines.push(current);
  }
  return lines;
}

const twoDigits = (n: number) => String(n).padStart(2, '0');
const auDate = (date: Date) => `${twoDigits(date.getDate())}/${twoDigits(date.getMonth() + 1)}/${date.getFullYear()}`;

export function reportPdfName(date = new Date()): string {
  return `latch-lease-report-${date.getFullYear()}-${twoDigits(date.getMonth() + 1)}-${twoDigits(date.getDate())}.pdf`;
}

type Style = { font?: PDFFont; size?: number; colour?: RGB; indent?: number; after?: number; bullet?: boolean; bar?: boolean };

/** Lay out every report item, with its suggested next step, as an A4 PDF to share with a rental agent. */
export async function buildReportPdf(report: Report, { sample = false, date = new Date() }: { sample?: boolean; date?: Date } = {}): Promise<Uint8Array> {
  const t = messages, p = messages.pdf, doc = await PDFDocument.create();
  const regular = await doc.embedFont(StandardFonts.Helvetica), bold = await doc.embedFont(StandardFonts.HelveticaBold);
  const italic = await doc.embedFont(StandardFonts.HelveticaOblique);
  doc.setTitle(p.title); doc.setSubject(report.headline); doc.setCreator('Latch'); doc.setProducer('Latch');
  doc.setLanguage('en-AU'); doc.setCreationDate(date); doc.setModificationDate(date);

  let page!: PDFPage, y = 0;
  const newPage = () => { page = doc.addPage(A4); y = A4[1] - MARGIN; };
  const ensure = (height: number) => { if (y - height < BOTTOM) newPage(); };
  const write = (text: string, { font = regular, size = 10.5, colour = ink, indent = 0, after = 0, bullet = false, bar = false }: Style = {}) => {
    const height = size * 1.45, x = MARGIN + indent;
    wrapText(text, font, size, WIDTH - indent).forEach((line, index) => {
      ensure(height); y -= height;
      if (bullet && index === 0) page.drawText('•', { x: x - 11, y: y + size * 0.35, size, font: regular, color: muted });
      if (bar) page.drawLine({ start: { x: x - 10, y: y - size * 0.1 }, end: { x: x - 10, y: y + height - size * 0.1 }, thickness: 1.5, color: rule });
      page.drawText(line, { x, y: y + size * 0.35, size, font, color: colour });
    });
    y -= after;
  };
  const divider = (gap: number) => {
    ensure(gap * 2); y -= gap;
    page.drawLine({ start: { x: MARGIN, y }, end: { x: MARGIN + WIDTH, y }, thickness: 0.75, color: rule });
    y -= gap;
  };
  const list = (heading: string, entries: string[], empty: string) => {
    ensure(42); write(heading, { font: bold, size: 12.5, after: 4 });
    if (!entries.length) write(empty, { colour: muted, after: 8 });
    for (const entry of entries) write(entry, { indent: 12, bullet: true, after: 3 });
    y -= 10;
  };

  newPage();
  write(sample ? p.sampleEyebrow : p.eyebrow, { font: bold, size: 8.5, colour: accent, after: 6 });
  write(report.headline, { font: bold, size: 20, after: 4 });
  write(report.summary, { size: 11, colour: muted, after: 8 });
  write(`${p.prepared} ${auDate(date)}  ·  ${p.version} ${report.rule_pack_sha.slice(0, 12)}  ·  ${report.engine_version}`,
    { size: 8.5, colour: muted, after: 10 });
  write(p.intro, { size: 10, after: 4 });
  write(report.disclaimer, { size: 9, colour: muted, after: 2 });
  divider(14);

  write(p.itemsTitle, { font: bold, size: 14, after: 6 });
  if (!report.items.length) write(p.noItems, { colour: muted, after: 6 });
  report.items.forEach((item, index) => {
    const level = getRiskLevel(item.severity), breach = item.outcome === 'breach';
    if (index) divider(12);
    ensure(110);
    write(`${twoDigits(index + 1)}   ${level ? t.risk[level] : t.riskUnavailable}  ·  ${breach ? t.breach : t.review}`,
      { font: bold, size: 8.5, colour: level ? riskColour[level] : muted, after: 4 });
    write(item.title, { font: bold, size: 13, after: 2 });
    write(breach ? t.breachExplanation : t.reviewExplanation, { size: 9, colour: muted, after: 6 });
    write(item.body, { after: 6 });
    if (item.quoted_clause) {
      write(t.clause, { font: bold, size: 9, colour: muted, indent: 12, bar: true });
      write(item.quoted_clause, { font: italic, size: 10, indent: 12, bar: true, after: 8 });
    }
    ensure(40);
    write(p.next, { font: bold, size: 10, colour: accent, after: 1 });
    write(item.next_action, { after: 4 });
    if (item.citation_label) write(item.citation_label, { size: 8.5, colour: muted, after: 2 });
    if (item.citation_excerpt) write(item.citation_excerpt, { font: italic, size: 8.5, colour: muted, indent: 12, bar: true, after: 2 });
  });
  divider(12);

  list(t.checked, report.checked, t.noChecks);
  list(t.notChecked, report.not_checked, '');

  const pages = doc.getPages();
  pages.forEach((each, index) => {
    const footer = `${p.footer} · ${index + 1} / ${pages.length}`;
    each.drawText(footer, { x: A4[0] - MARGIN - regular.widthOfTextAtSize(footer, 8), y: MARGIN - 24, size: 8, font: regular, color: muted });
  });
  return doc.save();
}

/** Build the PDF and hand it to the browser as a download. */
export async function downloadReportPdf(report: Report, sample = false): Promise<void> {
  const bytes = await buildReportPdf(report, { sample });
  const url = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: 'application/pdf' }));
  const link = Object.assign(document.createElement('a'), { href: url, download: reportPdfName() });
  document.body.append(link); link.click(); link.remove();
  // Revoke later: some browsers read the URL after click() returns
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
