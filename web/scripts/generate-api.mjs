import { readFile, mkdir, writeFile } from 'node:fs/promises';
import openapiTS, { astToString } from 'openapi-typescript';
const input = new URL('../../latch/api/openapi.json', import.meta.url);
const target = new URL('../src/lib/api/', import.meta.url);
await mkdir(target, { recursive: true });
await writeFile(new URL('schema.d.ts', target), astToString(await openapiTS(input)));
const schema = JSON.parse(await readFile(input, 'utf8'));
await writeFile(new URL('capabilities.ts', target),
  '// Generated from latch/api/openapi.json. Do not hand-edit.\n' +
  `export const supportsBondLodgedDate = ${Object.hasOwn(schema.components.schemas.TimelineInput.properties, 'bond_lodged_date')};\n`);
console.log('Generated API types and timeline capability.');
