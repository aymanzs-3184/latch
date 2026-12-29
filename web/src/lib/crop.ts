import type { components } from './api/schema';
export function cropRegion(bbox: components['schemas']['BBox'], padding = 0.08) {
  const { x0, y0, x1, y1 } = bbox;
  if (![x0, y0, x1, y1].every(Number.isFinite) || x1 <= x0 || y1 <= y0) return null;
  // Narrow vertical context keeps neighbouring form headings outside a value crop.
  const vertical = padding * 0.375;
  const left = Math.max(0, x0 - padding), top = Math.max(0, y0 - vertical);
  const width = Math.min(1, x1 + padding) - left, height = Math.min(1, y1 + vertical) - top;
  if (width <= 0 || height <= 0) return null;
  return { left, top, width, height };
}
