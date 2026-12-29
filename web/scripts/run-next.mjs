import { spawn } from 'node:child_process';
const [mode = 'dev'] = process.argv.slice(2);
const env = { ...process.env, NEXT_PUBLIC_API_MOCKS: '1' };
const child = spawn(process.execPath, ['node_modules/next/dist/bin/next', mode], { stdio: 'inherit', env });
child.on('exit', code => process.exit(code ?? 1));
