/** EXIF orientation, 1 when absent, null when metadata cannot safely be read. */
export function jpegOrientation(bytes: Uint8Array): number | null {
  if (bytes[0] !== 0xff || bytes[1] !== 0xd8) return null;
  const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let offset = 2;
  while (offset + 4 <= bytes.length) {
    if (bytes[offset] !== 0xff) return null;
    const marker = bytes[offset + 1];
    if (marker === 0xda || marker === 0xd9) return 1;
    const length = data.getUint16(offset + 2);
    if (length < 2 || offset + 2 + length > bytes.length) return null;
    const start = offset + 4, end = offset + 2 + length;
    if (marker === 0xe1 && String.fromCharCode(...bytes.slice(start, start + 6)) === 'Exif\0\0') {
      const tiff = start + 6;
      if (tiff + 8 > end) return null;
      const order = data.getUint16(tiff), little = order === 0x4949;
      if (order !== 0x4949 && order !== 0x4d4d || data.getUint16(tiff + 2, little) !== 42) return null;
      const directory = tiff + data.getUint32(tiff + 4, little);
      if (directory + 2 > end) return null;
      const count = data.getUint16(directory, little);
      if (directory + 2 + count * 12 > end) return null;
      for (let index = 0; index < count; index++) {
        const entry = directory + 2 + index * 12;
        if (data.getUint16(entry, little) !== 0x0112) continue;
        if (data.getUint16(entry + 2, little) !== 3 || data.getUint32(entry + 4, little) !== 1) return null;
        const orientation = data.getUint16(entry + 8, little);
        return orientation >= 1 && orientation <= 8 ? orientation : null;
      }
      return 1;
    }
    offset = end;
  }
  return null;
}
