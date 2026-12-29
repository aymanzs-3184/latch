'use client';
import type { InputHTMLAttributes } from 'react';

/** Text input keeps Australian dates independent of the browser's OS locale. */
export function DateInput(props: Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'inputMode' | 'placeholder' | 'lang'>) {
  return <input {...props} type="text" inputMode="numeric" lang="en-AU" placeholder="DD/MM/YYYY"
    title="DD/MM/YYYY" pattern="[0-9]{2}/[0-9]{2}/[0-9]{4}" maxLength={10} autoComplete="off"/>;
}
