'use client';
import { useRef } from 'react';

/** Native file selection with page-owned English labels and keyboard activation. */
export function FilePicker({ id, label, status, accept, capture, multiple = true, onSelect }: {
  id: string; label: string; status: string; accept: string; capture?: 'environment';
  multiple?: boolean;
  onSelect: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return <div className="file-picker">
    <button type="button" className="file-picker-button" aria-describedby={`${id}-status`}
      onClick={() => input.current?.click()}>{label}</button>
    <input ref={input} id={id} type="file" hidden aria-hidden="true" tabIndex={-1}
      multiple={multiple} accept={accept} capture={capture} onChange={event => {
        const selected = Array.from(event.currentTarget.files ?? []);
        if (selected.length) onSelect(selected);
        // State retains File objects; clearing permits selecting the same file again.
        event.currentTarget.value = '';
      }}/>
    <p id={`${id}-status`} className="file-picker-status" role="status" aria-live="polite">{status}</p>
  </div>;
}
