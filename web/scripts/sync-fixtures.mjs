import { readFile, writeFile, mkdir } from 'node:fs/promises';
const target = new URL('../src/mocks/fixtures/', import.meta.url);
await mkdir(target, { recursive: true });
for (const name of ['extraction_needs_input.json', 'extraction_ok.json']) {
  await writeFile(new URL(name, target), await readFile(new URL(`../../latch/contracts/fixtures/${name}`, import.meta.url)));
}
console.log('Synced redacted contract fixtures for browser mocks.');
