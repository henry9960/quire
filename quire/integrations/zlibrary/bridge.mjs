import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { failure, toolFor, unwrap } from './protocol.mjs';

// One bounded MCP session per request. stdin carries arguments, never shell text.
let client, transport, timer;
let answer;
try {
  const [{ Client }, { StdioClientTransport }] = await Promise.all([
    import('@modelcontextprotocol/sdk/client/index.js'), import('@modelcontextprotocol/sdk/client/stdio.js')]);
  const root = dirname(fileURLToPath(import.meta.resolve('zlibrary-mcp')));
  const { version } = JSON.parse(await readFile(resolve(root, '../package.json'), 'utf8'));
  if (version !== '1.4.0') throw Object.assign(new Error(), { code: 'version' });
  let input = '';
  for await (const chunk of process.stdin) {
    input += chunk;
    if (input.length > 1_000_000) throw Object.assign(new Error(), { code: 'protocol' });
  }
  const { operation, source = 'zlibrary', args = {} } = JSON.parse(input);
  client = new Client({ name: 'quire', version: '0.1.0' });
  transport = new StdioClientTransport({ command: process.execPath,
    args: [resolve(root, 'index.js')], cwd: resolve(root, '..'),
    env: { ...process.env, DEBUG: '0', ZLIBRARY_DEBUG: '0', NLTK_DATA: resolve(root, '../.nltk_data') }, stderr: 'pipe' });
  // Drain diagnostic output without disclosing upstream bodies or credentials.
  transport.stderr?.on('data', () => {});
  const timeout = operation === 'download' ? 180_000 : 70_000;
  const work = async () => {
    await client.connect(transport);
    const names = (await client.listTools()).tools.map(t => t.name);
    if (operation === 'inspect') return { version, tools: names };
    const name = toolFor(operation, source, names);
    return unwrap(await client.callTool({ name, arguments: args }, undefined, { timeout }));
  };
  const data = await Promise.race([work(), new Promise((_, reject) => {
    timer = setTimeout(() => reject(Object.assign(new Error(), { code: 'timeout' })), timeout);
  })]);
  answer = { ok: true, version, data };
} catch (error) {
  answer = { ok: false, code: ['version', 'protocol', 'timeout', 'blocked', 'html', 'rate', 'unavailable', 'setup', 'auth', 'link', 'unreachable', 'upstream'].includes(error.code)
    ? error.code : failure(String(error)) };
  if (['setup', 'upstream'].includes(answer.code) && parseInt(process.versions.node) < 22) answer.code = 'node';
} finally {
  clearTimeout(timer);
  await client?.close().catch(() => {});
  await transport?.close().catch(() => {});
}
process.stdout.write(JSON.stringify(answer));
