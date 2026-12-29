'use client';
import { use } from 'react';
import { useRouter } from 'next/navigation';
import { AppFrame } from '@/components/AppFrame';
import { ReviewForm } from '@/components/ReviewForm';
import { flowMessages } from '@/lib/flow-messages';

export default function ReviewPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = use(params), t = flowMessages, router = useRouter();
  return <AppFrame><section className="flow-heading"><h1>{t.reviewTitle}</h1><p>{t.reviewIntro}</p></section>
    <ReviewForm jobId={jobId} onDone={() => router.replace(`/check/${jobId}`)}/>
  </AppFrame>;
}
