'use client';
import { useEffect, useState } from 'react';
import { api } from './api/client';
import { watchJob } from './poll';
import type { components } from './api/schema';
export function useJob(jobId: string, attempt: number) {
  const [job, setJob] = useState<components['schemas']['JobView'] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => watchJob({
    load: signal => api.job(jobId, signal), onJob: value => { setError(null); setJob(value); }, onError: setError,
    visible: () => document.visibilityState !== 'hidden',
    subscribe: callback => { document.addEventListener('visibilitychange', callback); return () => document.removeEventListener('visibilitychange', callback); },
  }), [jobId, attempt]);
  return { job, error };
}
