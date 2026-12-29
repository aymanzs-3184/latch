import type { components } from './api/schema';

export type ComparisonResult = components['schemas']['ComparisonResult'];
export type ComparisonChange = components['schemas']['Change'];
export type ComparisonSpan = components['schemas']['TextSpan'];
export const MAX_COMPARISON_BYTES = 10 * 1024 * 1024;
export const COMPARISON_ACCEPT = '.pdf,.docx,.jpg,.jpeg,.png';
const types: Record<string, components['schemas']['ComparisonFile']['content_type']> = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png',
};

export function comparisonType(file: Pick<File, 'name' | 'size'>) {
  const type = types[file.name.split('.').pop()?.toLowerCase() ?? ''];
  if (!type) throw new Error('Choose a PDF, Word (.docx), JPG or PNG file.');
  if (!file.size || file.size > MAX_COMPARISON_BYTES) throw new Error('Each file must be between 1 byte and 10 MB.');
  return type;
}

export async function comparisonFile(file: File, signal: AbortSignal): Promise<components['schemas']['ComparisonFile']> {
  const content_type = comparisonType(file);
  const bytes = new Uint8Array(await file.arrayBuffer());
  signal.throwIfAborted();
  const chunks: string[] = [];
  for (let i = 0; i < bytes.length; i += 8192) chunks.push(String.fromCharCode(...bytes.subarray(i, i + 8192)));
  return { filename: file.name.slice(0, 200), content_type, data_base64: btoa(chunks.join('')) };
}

const errors: Record<string, string> = {
  comparison_model_unavailable: 'Comparison is not ready on this server yet. Please try again later.',
  comparison_converter_unavailable: 'Word conversion is unavailable. Please export both files as PDF and try again.',
  comparison_unreadable: 'A file could not be read. Use clear documents with no more than 20 pages each.',
  unreadable_page: 'At least one page could not be read. Upload a clearer copy or a PDF with selectable text.',
  document_too_complex: 'This document has too much text to compare. Try a shorter version.',
  file_too_large: 'Each file must be no larger than 10 MB.',
  comparison_too_large: 'The comparison is too large. Use files up to 10 MB each.',
  comparison_busy: 'Another comparison is running. Please try again shortly.',
  rate_limited: 'Too many comparisons. Please try again later.',
  invalid_file: 'A file could not be read. Please choose it again or export it as PDF.',
};
export function comparisonError(code: string): string {
  return errors[code] ?? 'We could not compare these files. Please try again.';
}

// --- risk change between the two versions' lease checks (GET /v1/comparisons/risk) ---------
export type RiskComparison = components['schemas']['RiskComparison'];
export type RiskChange = components['schemas']['RiskChange'];
export type SeverityCounts = components['schemas']['SeverityCounts'];

export const riskDirectionCopy: Record<RiskComparison['direction'], { label: string; title: string; text: string }> = {
  improved: { label: 'Good change', title: 'The update lowers the risk Latch found',
    text: 'Items flagged in the old lease are gone or less serious in the updated lease, and no new items were flagged.' },
  worsened: { label: 'Bad change', title: 'The update adds risk',
    text: 'The updated lease has items that were not flagged in the old lease, or items that became more serious.' },
  mixed: { label: 'Mixed change', title: 'The update removes some risk and adds some',
    text: 'Some flagged items are gone, but the updated lease also has new or more serious items. Read both lists below.' },
  unchanged: { label: 'No change in risk', title: 'The update does not change the risk Latch found',
    text: 'The same items are flagged in both versions, or neither version has flagged items.' },
};

export const riskKindCopy: Record<RiskChange['kind'], string> = {
  removed: 'Risk removed by the update',
  added: 'New risk in the update',
  reduced: 'Risk lowered by the update',
  increased: 'Risk raised by the update',
  remaining: 'Still in the updated lease',
  unclear: 'Could not compare',
};

export const riskReasonCopy: Record<RiskChange['reason'], string> = {
  clause_removed: 'The clause is not in the updated lease.',
  clause_added: 'This clause is new in the updated lease.',
  clause_reworded: 'The clause was reworded.',
  same_wording: 'The wording is the same in both versions.',
  rule_assessed: 'The rule check assessed both versions.',
  rule_not_assessed: 'The rule check could not assess one version (information missing or the check is not switched on), so this is not counted either way.',
};

/** "1 high, 2 medium" — only the levels present; "none" when every count is zero. */
export function severityCountText(counts: SeverityCounts): string {
  const parts = (['high', 'medium', 'low'] as const).filter(level => counts[level] > 0).map(level => `${counts[level]} ${level}`);
  return parts.length ? parts.join(', ') : 'none';
}

/** Group changes in the order the server sends them, keeping only non-empty groups. */
export function groupRiskChanges(changes: readonly RiskChange[]): [RiskChange['kind'], RiskChange[]][] {
  const groups = new Map<RiskChange['kind'], RiskChange[]>();
  for (const change of changes) groups.set(change.kind, [...(groups.get(change.kind) ?? []), change]);
  return [...groups.entries()];
}
