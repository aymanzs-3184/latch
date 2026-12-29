import type { components } from './api/schema';
type Job = components['schemas']['JobView'];
export type PollOptions = {
  load: (signal: AbortSignal) => Promise<Job>; onJob: (job: Job) => void; onError: (error: unknown) => void;
  visible: () => boolean; subscribe: (callback: () => void) => () => void;
  setTimer?: (callback: () => void, ms: number) => ReturnType<typeof setTimeout>;
  clearTimer?: (timer: ReturnType<typeof setTimeout>) => void;
};
export function watchJob(options: PollOptions): () => void {
  const setTimer = options.setTimer ?? setTimeout, clearTimer = options.clearTimer ?? clearTimeout;
  let stopped = false, terminal = false, inflight = false, resume = false, failures = 0;
  let timer: ReturnType<typeof setTimeout> | undefined, controller: AbortController | undefined;
  const schedule = (ms: number) => { if (!stopped && !terminal && options.visible()) timer = setTimer(() => { timer = undefined; void poll(); }, ms); };
  const poll = async () => {
    if (stopped || terminal || inflight || !options.visible()) return;
    inflight = true; controller = new AbortController();
    try {
      const job = await options.load(controller.signal);
      if (stopped || controller.signal.aborted) return;
      failures = 0; terminal = ['succeeded', 'failed', 'needs_input'].includes(job.status);
      options.onJob(job);
      if (!terminal) schedule(Math.max(25, job.poll_after_ms));
    } catch (error) {
      if (stopped || controller.signal.aborted) return;
      options.onError(error);
      terminal = error instanceof Error && error.message === 'not_found';
      if (!terminal) schedule(Math.min(10_000, 1000 * 2 ** failures++));
    } finally {
      inflight = false;
      if (resume) { resume = false; schedule(0); }
    }
  };
  const unsubscribe = options.subscribe(() => {
    if (timer !== undefined) { clearTimer(timer); timer = undefined; }
    if (!options.visible()) controller?.abort();
    else if (inflight) resume = true;
    else schedule(0);
  });
  void poll();
  return () => { stopped = true; controller?.abort(); if (timer !== undefined) clearTimer(timer); unsubscribe(); };
}
