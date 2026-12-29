import { PDFDocument } from 'pdf-lib';
import { jpegOrientation } from './jpeg.ts';
export const MAX_BYTES = 15 * 1024 * 1024;
const imageTypes = new Set(['image/jpeg', 'image/png', 'image/heic']);
export const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
// Some browsers report '' for .docx when Word isn't installed, so fall back to the name
export const isDocx = (file: File) => file.type === DOCX || (!file.type && file.name.toLowerCase().endsWith('.docx'));
export async function prepareFile(files: File[]): Promise<File> {
  if (!files.length || files.some(file => !file.size)) throw new Error('empty_file');
  if (files.length === 1 && files[0].type === 'application/pdf') {
    if (files[0].size > MAX_BYTES) throw new Error('too_large');
    return files[0];
  }
  if (files.length === 1 && isDocx(files[0])) {
    // Sent as-is; the server converts Word to PDF
    if (files[0].size > MAX_BYTES) throw new Error('too_large');
    return files[0].type === DOCX ? files[0] : new File([files[0]], files[0].name, { type: DOCX });
  }
  if (files.some(file => !imageTypes.has(file.type))) throw new Error('unsupported_file');
  const create = async (downscale: boolean) => {
    const pdf = await PDFDocument.create();
    for (const file of files) {
      let bytes: Uint8Array;
      if (file.type === 'image/jpeg' && !downscale) {
        const original = new Uint8Array(await file.arrayBuffer());
        // Preserve normal JPEG bytes. Rotate/mirror phone photos using EXIF-aware decode.
        bytes = jpegOrientation(original) === 1 ? original : await imageBytes(file, false);
      } else bytes = await imageBytes(file, downscale);
      const image = await pdf.embedJpg(bytes);
      const dimensions: [number, number] = image.width > image.height ? [842, 595] : [595, 842];
      const page = pdf.addPage(dimensions);
      const ratio = Math.min((dimensions[0] - 48) / image.width, (dimensions[1] - 48) / image.height);
      page.drawImage(image, { x: (dimensions[0] - image.width * ratio) / 2,
        y: (dimensions[1] - image.height * ratio) / 2, width: image.width * ratio, height: image.height * ratio });
    }
    const bytes = await pdf.save();
    return new File([new Uint8Array(bytes)], 'lease-photos.pdf', { type: 'application/pdf' });
  };
  let result = await create(false);
  if (result.size > MAX_BYTES) result = await create(true);
  if (result.size > MAX_BYTES) throw new Error('too_large');
  return result;
}
async function imageBytes(file: File, downscale: boolean): Promise<Uint8Array> {
  let bitmap: ImageBitmap;
  try { bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' }); }
  catch { throw new Error('image_decode'); }
  try {
    const scale = downscale ? Math.min(1, 2400 / Math.max(bitmap.width, bitmap.height)) : 1;
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale)); canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('image_decode');
    ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, canvas.width, canvas.height); ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(value => value ? resolve(value) : reject(new Error('image_decode')), 'image/jpeg', downscale ? 0.85 : 0.95));
    return new Uint8Array(await blob.arrayBuffer());
  } finally { bitmap.close(); }
}
