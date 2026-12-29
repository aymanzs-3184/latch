'use client';
import { useEffect } from 'react';
import { MOCKS } from '@/mocks/browser';
export function ServiceWorker() {
  useEffect(() => {
    if (!MOCKS && process.env.NODE_ENV === 'production' && 'serviceWorker' in navigator) {
      // Replace a development worker when switching to the real API on this origin.
      navigator.serviceWorker.getRegistrations().then(async registrations => {
        for (const registration of registrations) if (registration.active?.scriptURL.endsWith('/mockServiceWorker.js')) await registration.unregister();
        await navigator.serviceWorker.register('/sw.js');
      }).catch(() => {});
    }
  }, []);
  return null;
}
