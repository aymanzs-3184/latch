'use client';
import { useState } from 'react';
import type { components } from '@/lib/api/schema';
import { cropRegion } from '@/lib/crop';
/** Zoom with the actual image aspect ratio; no image bytes pass through a proxy. */
export function CropView({ url, bbox, alt, onError }: { url: string; bbox: components['schemas']['BBox']; alt: string; onError: () => void }) {
  const [imageRatio, setImageRatio] = useState(1);
  const crop = cropRegion(bbox);
  if (!crop) return null;
  return <div className="crop-preview" style={{ width: '100%', overflow: 'hidden', position: 'relative', aspectRatio: `${imageRatio * crop.width / crop.height}` }}>
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img src={url} alt={alt} referrerPolicy="no-referrer" onError={onError} onLoad={event => setImageRatio(event.currentTarget.naturalWidth / event.currentTarget.naturalHeight)}
      style={{ position: 'absolute', width: `${100 / crop.width}%`, maxWidth: 'none', left: `${-100 * crop.left / crop.width}%`, top: `${-100 * crop.top / crop.height}%` }}/>
  </div>;
}
