import type { components } from './api/schema';
import { readyMocks } from '@/mocks/browser';
export async function uploadFile(file: File, upload: components['schemas']['PresignedUpload'],
  onProgress: (percent: number) => void, signal: AbortSignal): Promise<void> {
  await readyMocks();
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    signal.addEventListener('abort', abort, { once: true });
    xhr.open(upload.method, upload.url);
    for (const [name, value] of Object.entries(upload.headers)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = event => { if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100)); };
    xhr.onload = () => { signal.removeEventListener('abort', abort); if (xhr.status >= 200 && xhr.status < 300) { onProgress(100); resolve(); } else reject(new Error('upload_failed')); };
    xhr.onerror = () => { signal.removeEventListener('abort', abort); reject(new Error('upload_failed')); };
    xhr.onabort = () => { signal.removeEventListener('abort', abort); reject(new DOMException('Aborted', 'AbortError')); };
    if (signal.aborted) { signal.removeEventListener('abort', abort); reject(new DOMException('Aborted', 'AbortError')); return; }
    xhr.send(file);
  });
}
