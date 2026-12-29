import { api } from './api/client';
import { prepareFile } from './stitch';
import { uploadFile } from './upload';

export type VersionSide = 'old' | 'new';
export type StartedCheck = { documentId: string; jobId: string };
export type StartedChecks = Record<VersionSide, StartedCheck>;

/** A failure starting one version's check; `message` is a flow error code (see errorText). */
export class VersionCheckError extends Error {
  constructor(public readonly side: VersionSide, code: string) { super(code); }
}

/**
 * Start an ordinary lease check for each version, old first. Sequential on purpose: the first
 * POST /v1/documents creates the case cookie, so the second joins the same case and the risk
 * comparison can read both. Any document created before a failure or cancel is deleted.
 */
export async function startVersionChecks(files: Record<VersionSide, File>, signal: AbortSignal): Promise<StartedChecks> {
  const started: Partial<StartedChecks> = {}, created: string[] = [];
  const aborted = () => { if (signal.aborted) throw new DOMException('Aborted', 'AbortError'); };
  let side: VersionSide = 'old';
  try {
    for (side of ['old', 'new'] as const) {
      const file = await prepareFile([files[side]]); aborted();
      const document = await api.createDocument({ filename: file.name.slice(0, 200), content_type: file.type as 'application/pdf', size_bytes: file.size });
      created.push(document.document_id); aborted();
      await uploadFile(file, document.upload, () => {}, signal); aborted();
      const job = await api.startCheck(document.document_id, { timeline: {}, locale: 'en' });
      started[side] = { documentId: document.document_id, jobId: job.job_id };
    }
    return started as StartedChecks;
  } catch (error) {
    await Promise.all(created.map(id => api.remove(id).catch(() => {})));
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new VersionCheckError(side, error instanceof Error ? error.message : 'internal');
  }
}

/** Best-effort removal of both versions' stored documents and results. */
export async function removeVersionChecks(checks: StartedChecks): Promise<void> {
  await Promise.all([api.remove(checks.old.documentId), api.remove(checks.new.documentId)]);
}
