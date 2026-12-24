export interface PdfBBox {
  key: string;
  bbox: number[]; // PDF points [x0, y0, x1, y1]
}

/** Find smallest-area bounding box containing PDF point (px, py), with small tolerance for line hits. */
export function findHitBBox(bboxes: PdfBBox[], px: number, py: number, width: number, height: number): PdfBBox | null {
  if (width <= 0 || height <= 0) return null;
  let best: PdfBBox | null = null;
  let bestArea = Infinity;
  for (const item of bboxes) {
    const [x0, y0, x1, y1] = item.bbox;
    if (px >= x0 - 1.5 && px <= x1 + 1.5 && py >= y0 - 1.2 && py <= y1 + 1.2) {
      const area = Math.max(1, (x1 - x0) * (y1 - y0));
      if (area < bestArea) {
        bestArea = area;
        best = item;
      }
    }
  }
  return best;
}
