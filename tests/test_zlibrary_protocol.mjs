import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { cpSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { failure, toolFor, unwrap } from '../quire/integrations/zlibrary/protocol.mjs';

test('1.4 search names are discovered and never replaced with the 2.0 name', () => {
  assert.equal(toolFor('search', 'zlibrary', ['search_books']), 'search_books');
  for (const source of ['annas', 'libgen']) assert.throws(() => toolFor('search', source, ['search_multi_source']), {code:'version'});
  assert.throws(() => toolFor('search', 'zlibrary', ['search']), { code: 'version' });
});
test('structured and JSON text results decode; malformed responses fail', () => {
  const data = { books: [] };
  assert.deepEqual(unwrap({ structuredContent: data }), data);
  assert.deepEqual(unwrap({ content: [{ type: 'text', text: JSON.stringify(data) }] }), data);
  for (const text of ['null', '[]', 'broken']) assert.throws(() => unwrap({ content: [{type:'text',text}] }), {code:'protocol'});
  assert.throws(() => unwrap({content:[{type:'text',text:'<html>login</html>'}]}), {code:'html'});
});
test('upstream errors are classified without invented quota warnings', () => {
  for (const [text, code] of [['DiamWall HTTP 503','blocked'], ['HTTP 429','rate'], ['HTTP 503','unavailable'],
    ['JSONDecodeError','html'], ['EAPI login failed','auth'], ["Client error '400 Bad Request' for url 'https://example.org/eapi/user/login'",'auth'], ['EAPI returned no download link for book 14031','link'], ['ConnectError: All connection attempts failed','unreachable'], ['No module named httpx','setup'],
    ["Cannot find package 'zlibrary-mcp' imported from bridge.mjs",'setup'], ['This usually means .venv is corrupted','setup']]) {
    assert.equal(failure(text), code);
    assert.throws(() => unwrap({isError:true,content:[{type:'text',text}]}), {code});
  }
  assert.equal(failure('download failed'), 'upstream');
});
test('a computer without the setup is told so', () => {
  const folder = mkdtempSync(join(tmpdir(), 'quire-'));
  try {
    for (const name of ['bridge.mjs', 'protocol.mjs'])
      cpSync(fileURLToPath(new URL(`../quire/integrations/zlibrary/${name}`, import.meta.url)), join(folder, name));
    const { stdout } = spawnSync(process.execPath, [join(folder, 'bridge.mjs')], { input: '{"operation":"inspect"}', encoding: 'utf8' });
    assert.deepEqual(JSON.parse(stdout), { ok: false, code: parseInt(process.versions.node) < 22 ? 'node' : 'setup' });
  } finally { rmSync(folder, { recursive: true }); }
});
