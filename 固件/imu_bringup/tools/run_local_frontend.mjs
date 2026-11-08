// Run C's isolated integration copy; all dependencies/cache stay on D:.
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import fs from 'node:fs';

const runtime = 'D:/Espressif/local-integration/neckmonitor';
const frontend = path.join(runtime, 'frontend');
const viteModule = path.join(frontend, 'node_modules/vite/dist/node/index.js');
if (!fs.existsSync(viteModule)) {
  throw new Error('Prepare the local frontend copy and install its locked dependencies first.');
}
process.env.VITE_API_BASE = 'http://127.0.0.1:8080';
process.env.VITE_DEVICE_ID = 'neck-001';
process.env.TEMP = path.join(runtime, 'tmp');
process.env.TMP = process.env.TEMP;
process.chdir(frontend);
const { createServer } = await import(pathToFileURL(viteModule).href);
const server = await createServer({
  root: frontend,
  configFile: path.join(frontend, 'vite.config.js'),
  cacheDir: path.join(runtime, 'cache/vite'),
  clearScreen: false,
  server: { host: '127.0.0.1', port: 5173, strictPort: true, open: false },
});
await server.listen();
console.log('BENCH LOCAL: historical device data replay; device=neck-001.');
server.printUrls();
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.once(signal, async () => { await server.close(); process.exit(0); });
}
