'use client';
import { AppFrame, ErrorState } from '@/components/AppFrame';
export default function NotFound() { return <AppFrame><ErrorState error={new Error('not_found')}/></AppFrame>; }
