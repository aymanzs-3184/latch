import { http, HttpResponse, delay } from 'msw';
import type { components } from '@/lib/api/schema';
import { canonicalValue } from '@/lib/canonical';
import extraction from './fixtures/extraction_needs_input.json';
import en from './fixtures/report_en.json';

type Job = components['schemas']['JobView'];
type Field = components['schemas']['ReviewField'];
type Demo = { document_id: string; job_id: string; determination_id: string; size: number;
  uploaded: boolean; polls: number; answered: boolean; scenario: string; deleted: boolean };
const documents = new Map<string, Demo>();
const jobs = new Map<string, Demo>();
const reports = new Map<string, Demo>();
const problem = (status: number, code: string) => HttpResponse.json(
  { type: 'about:blank', title: code, status, code }, { status, headers: { 'Content-Type': 'application/problem+json' } },
);
const view = (record: Demo, status: Job['status'], stage: Job['stage']): Job => ({
  document_id: record.document_id, job_id: record.job_id, status, stage,
  determination_id: status === 'succeeded' ? record.determination_id : null,
  error_code: status === 'failed' ? record.scenario : null, poll_after_ms: 350,
});
const reviewFields = (): Field[] => (['bond_amount', 'agreement_date'] as const).map(name => ({
  name, kind: name === 'bond_amount' ? 'money' : 'date', proposed_value: extraction.fields[name].value,
  confidence: name === 'agreement_date' ? 0.7 : extraction.fields[name].confidence,
  // This SVG is a synthetic illustration, not the source PDF for the fixtures.
  page_image_url: '/demo-redacted-page.svg', bbox: name === 'bond_amount'
    ? { page: 1, x0: 0.157, y0: 0.65, x1: 0.40, y1: 0.706 }
    : { page: 1, x0: 0.157, y0: 0.225, x1: 0.57, y1: 0.272 }, options: null,
}));
export const handlers = [
  http.get('/api/healthz', () => HttpResponse.json({ ok: true })),
  http.post('/api/v1/documents', async ({ request }) => {
    const body = await request.json() as components['schemas']['CreateDocumentRequest'];
    if (!(body.size_bytes > 0 && body.size_bytes <= 15 * 1024 * 1024)) return problem(422, 'invalid_value');
    const id = crypto.randomUUID();
    const record: Demo = { document_id: id, job_id: crypto.randomUUID(), determination_id: crypto.randomUUID(),
      size: body.size_bytes, uploaded: false, polls: 0, answered: false,
      scenario: request.headers.get('X-Latch-Demo-Scenario') ?? 'happy', deleted: false };
    documents.set(id, record); jobs.set(record.job_id, record); reports.set(record.determination_id, record);
    return HttpResponse.json({ document_id: id, upload: { url: `${location.origin}/mock-upload/${id}`,
      method: 'PUT', headers: { 'Content-Type': body.content_type }, expires_at: new Date(Date.now() + 600_000).toISOString() } }, { status: 201 });
  }),
  http.put('/mock-upload/:id', async ({ params, request }) => {
    const record = documents.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    if ((await request.arrayBuffer()).byteLength !== record.size) return problem(409, 'upload_mismatch');
    record.uploaded = true; // No uploaded bytes retained.
    return new HttpResponse(null, { status: 200 });
  }),
  http.post('/api/v1/documents/:id/checks', async ({ params }) => {
    const record = documents.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    if (!record.uploaded) return problem(409, 'upload_missing');
    return HttpResponse.json(view(record, 'queued', 'render'), { status: 202 });
  }),
  http.get('/api/v1/jobs/:id', async ({ params }) => {
    await delay(60);
    const record = jobs.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    record.polls++;
    if (record.polls >= 3 && ['unreadable_document', 'not_a_lease', 'internal'].includes(record.scenario)) return HttpResponse.json(view(record, 'failed', 'extract'));
    if (record.polls >= 3 && record.scenario === 'needs_input' && !record.answered) return HttpResponse.json(view(record, 'needs_input', 'gate'));
    if (record.polls >= 6) return HttpResponse.json(view(record, 'succeeded', 'done'));
    const stages: Job['stage'][] = ['render', 'redact', 'extract', 'classify', 'rules', 'report'];
    return HttpResponse.json(view(record, 'running', stages[Math.min(record.polls - 1, 5)]));
  }),
  http.get('/api/v1/jobs/:id/review', ({ params }) => {
    const record = jobs.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    if (record.scenario !== 'needs_input' || record.answered || record.polls < 3) return problem(409, 'not_awaiting_input');
    return HttpResponse.json({ job_id: record.job_id, fields: reviewFields() });
  }),
  http.post('/api/v1/jobs/:id/answers', async ({ params, request }) => {
    const record = jobs.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    if (record.answered || record.scenario !== 'needs_input') return problem(409, 'not_awaiting_input');
    const body = await request.json() as components['schemas']['AnswersRequest'];
    if (!Object.hasOwn(body.answers, 'agreement_date') || !Object.hasOwn(body.answers, 'bond_amount')) return problem(422, 'invalid_value');
    try {
      for (const [name, value] of Object.entries(body.answers)) {
        const field = reviewFields().find(f => f.name === name);
        if (!field) return problem(422, 'unknown_field');
        if (value === null && name === 'agreement_date') return problem(422, 'invalid_value');
        if (value !== null) canonicalValue(field.kind, value, field.options ?? undefined);
      }
    } catch { return problem(422, 'invalid_value'); }
    record.answered = true; record.polls = 3;
    return HttpResponse.json(view(record, 'running', 'classify'), { status: 202 });
  }),
  http.get('/api/v1/reports/:id', ({ params }) => {
    const record = reports.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    if (record.polls < 6) return problem(409, 'not_ready');
    return HttpResponse.json({ ...en, document_id: record.document_id }, { headers: { 'Cache-Control': 'no-store' } });
  }),
  http.delete('/api/v1/documents/:id', ({ params }) => {
    const record = documents.get(String(params.id));
    if (!record || record.deleted) return problem(404, 'not_found');
    record.deleted = true; documents.delete(record.document_id); jobs.delete(record.job_id); reports.delete(record.determination_id);
    return new HttpResponse(null, { status: 204 });
  }),
  http.all('/api/*', () => problem(501, 'unsupported_route')),
];
