'use client';
import { AppFrame, ErrorState } from '@/components/AppFrame';
export default function ErrorPage({ reset }: { reset: () => void }) {
  return <AppFrame><ErrorState error={new Error('internal')} retry={reset}/></AppFrame>;
}
