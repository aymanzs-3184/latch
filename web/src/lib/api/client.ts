import createClient from 'openapi-fetch';
import type { paths, components } from './schema';
import { readyMocks } from '@/mocks/browser';

export class ApiError extends Error {
  constructor(public readonly code: string) { super(code); }
}
function errorCode(error: unknown): string {
  return typeof error === 'object' && error !== null && 'code' in error && typeof error.code === 'string'
    ? error.code : 'internal';
}
function dataOrThrow<T>(result: { data?: T; error?: unknown }): T {
  if (result.data === undefined) throw new ApiError(errorCode(result.error));
  return result.data;
}
const client = createClient<paths>({ baseUrl: '/api', credentials: 'same-origin', cache: 'no-store',
  fetch: async input => { await readyMocks(); return fetch(input); },
});
export const api = {
  async compare(body: components['schemas']['ComparisonRequest'], signal: AbortSignal) {
    return dataOrThrow(await client.POST('/v1/comparisons', { body, signal, credentials: 'omit' }));
  },
  async riskComparison(old: string, updated: string, signal?: AbortSignal) {
    return dataOrThrow(await client.GET('/v1/comparisons/risk', { params: { query: { old, new: updated } }, signal }));
  },
  async createDocument(body: components['schemas']['CreateDocumentRequest'], scenario?: string) {
    return dataOrThrow(await client.POST('/v1/documents', { body,
      ...(scenario ? { headers: { 'X-Latch-Demo-Scenario': scenario } } : {}),
    }));
  },
  async startCheck(document_id: string, body: components['schemas']['StartCheckRequest']) {
    return dataOrThrow(await client.POST('/v1/documents/{document_id}/checks', { body, params: { path: { document_id } } }));
  },
  async job(job_id: string, signal?: AbortSignal) {
    return dataOrThrow(await client.GET('/v1/jobs/{job_id}', { params: { path: { job_id } }, signal }));
  },
  async review(job_id: string, signal?: AbortSignal) {
    return dataOrThrow(await client.GET('/v1/jobs/{job_id}/review', { params: { path: { job_id } }, signal }));
  },
  async answers(job_id: string, answers: components['schemas']['AnswersRequest']['answers']) {
    return dataOrThrow(await client.POST('/v1/jobs/{job_id}/answers', { body: { answers }, params: { path: { job_id } } }));
  },
  async report(determination_id: string, signal?: AbortSignal) {
    const report = dataOrThrow(await client.GET('/v1/reports/{determination_id}', { params: { path: { determination_id }, query: { locale: 'en' } }, signal }));
    if (report.locale !== 'en') throw new ApiError('unexpected_report_language');
    return report;
  },
  async remove(document_id: string) {
    const result = await client.DELETE('/v1/documents/{document_id}', { params: { path: { document_id } } });
    if (!result.response.ok) throw new ApiError(errorCode(result.error));
  },
};
