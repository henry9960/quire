"""MCP integration without live credentials or internet access."""
import io
import json
import os
import subprocess
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from quire import sources, zlibrary_source
from quire.sources import Finder, Found, Web
from quire.util import QuireError
from quire.zlibrary_source import ZLibraryMCP


def made(**extra):
    return ZLibraryMCP("custom-1", {"type": "zlibrary_mcp", "name": "Z-Library", **extra})


BOOK = {"id": "7", "hash": "secret-handle", "title": "Emma", "authors": ["Jane Austen"], "extension": "EPUB", "filesize": 1234, "rating": "4.25"}


def test_mcp_rows_keep_private_handles_and_numeric_sizes(monkeypatch):
    s = made()
    monkeypatch.setattr(s, "_call", lambda op, args: {"books": [BOOK, None, {**BOOK, "extension": "exe"}, {**BOOK, "hash": ""}]})
    finder = Finder(s)
    result = finder.search("Emma")
    row, = result['results']
    assert row['authors'] == ['Jane Austen'] and row['size'] == 1234 and row['format'] == 'epub'
    assert row['rating'] == 4.25
    assert 'secret-handle' not in json.dumps(result)
    assert json.loads(finder.result(row['key'])[1].where) == BOOK


def test_only_zlibrary_is_supported():
    for other in ['annas', 'libgen']:
        with pytest.raises(QuireError, match='Z-Library only'):
            made(source=other)


def test_search_failure_is_reported(monkeypatch):
    s = made()
    def fail(*a): raise QuireError('Z-Library returned HTML instead of JSON.')
    monkeypatch.setattr(s, 'search', fail)
    result = Finder(s).search('Emma')
    assert result['results'] == [] and 'HTML instead' in result['problems'][0]['message']


def test_mcp_download_uses_full_handle_and_private_folder(monkeypatch, tmp_path):
    s = made()
    def call(op, args):
        assert op == 'download' and args['bookDetails'] == BOOK and args['process_for_rag'] is False
        path = Path(args['outputDir']) / 'emma.epub'
        path.write_bytes(b'example book')
        return {'file_path': str(path)}
    monkeypatch.setattr(s, '_call', call)
    dest, progress = tmp_path / 'result', []
    s.fetch(Found('Emma', [], where=json.dumps(BOOK)), dest, progress.append)
    assert dest.read_bytes() == b'example book' and progress == [1.0]
    assert list(tmp_path.iterdir()) == [dest]


def test_mcp_cannot_copy_arbitrary_local_file(monkeypatch, tmp_path):
    s, outside = made(), tmp_path / 'private'
    outside.write_bytes(b'private')
    monkeypatch.setattr(s, '_call', lambda *a: {'file_path': str(outside)})
    with pytest.raises(QuireError, match='download folder'):
        s.fetch(Found('Emma', [], where=json.dumps(BOOK)), tmp_path / 'result', lambda _: None)
    assert not (tmp_path / 'result').exists()


@pytest.mark.parametrize('code, message', [('html','HTML instead'), ('rate','429'), ('unavailable','503'), ('version','1.4.0'), ('blocked','browser check'), ('setup','quire.setup_search'), ('node','Node.js 22')])
def test_bridge_error_codes_do_not_expose_upstream_body(monkeypatch, code, message):
    monkeypatch.setattr(zlibrary_source, 'find_program', lambda _: 'node')
    def run(cmd, given, timeout, env):
        assert len(cmd) == 2 and 'secret' not in str(cmd) + given and env['ZLIBRARY_PASSWORD'] == 'secret'
        return SimpleNamespace(returncode=0, stdout=json.dumps({'ok':False,'code':code,'body':'secret'}), stderr='secret')
    monkeypatch.setattr(zlibrary_source, '_run', run)
    with pytest.raises(QuireError, match=message) as e:
        made(env={'ZLIBRARY_PASSWORD':'secret'})._call('search', {'query':'test'})
    assert 'secret' not in str(e.value) and 'limit there is used up' not in str(e.value)


@pytest.mark.parametrize('status, message', [(429,'rate limiting'), (503,'temporarily unavailable')])
def test_http_status_is_not_a_download_quota(monkeypatch, status, message):
    w = Web('http://127.0.0.1', 0)
    def fail(*a, **k): raise urllib.error.HTTPError(w.origin, status, 'error', {'Retry-After':'10'}, io.BytesIO(b'<html>error</html>'))
    monkeypatch.setattr(w._opener, 'open', fail)
    with pytest.raises(QuireError, match=message) as e: w.read(w.origin)
    assert 'quota' not in str(e.value) and 'limit there' not in str(e.value)


@pytest.mark.parametrize('value, expected', [(4.25,4.25), ('3.8',3.8), (0,0), (5,5), (None,None), ('',None), ('unknown',None), (True,None), ('NaN',None), (float('inf'),None), (6,None), (-1,None)])
def test_rating_is_optional_and_out_of_five(value, expected):
    assert zlibrary_source.rating(value) == expected


def test_only_zlibrary_config_is_loaded(monkeypatch, tmp_path):
    file = tmp_path / 'sources.json'
    file.write_text(json.dumps([{'name':'OPDS','base_url':'https://example.org'}, {'type':'zlibrary_mcp','source':'annas','name':'Anna'}, {'type':'zlibrary_mcp','name':'Z-Library','env':{'ZLIBRARY_PASSWORD':'${PASSWORD}'}}]))
    (tmp_path / '.env').write_text('PASSWORD=secret')
    monkeypatch.setenv('QUIRE_CUSTOM_SOURCES_FILE', str(file))
    monkeypatch.setenv('QUIRE_CATALOGUES', str(file))
    finder = Finder()
    assert len(finder.sources()) == 1 and finder.sources()[0].id == 'zlibrary'
    assert finder.sources()[0]._env['ZLIBRARY_PASSWORD'] == 'secret'


def test_bad_config_does_not_break_app_start(monkeypatch, tmp_path):
    file = tmp_path / 'sources.json'
    file.write_text('{invalid')
    monkeypatch.setenv('QUIRE_CUSTOM_SOURCES_FILE', str(file))
    result = Finder().search('Emma')
    assert result['results'] == [] and 'configuration' in result['problems'][0]['message']


def test_without_node_it_says_how_to_set_up(monkeypatch):
    monkeypatch.setattr(zlibrary_source, 'find_program', lambda _: None)
    with pytest.raises(QuireError, match='quire.setup_search'):
        made().search('Emma')


@pytest.mark.parametrize('start', [b'', b'\xef\xbb\xbf'])
def test_settings_copied_from_windows(monkeypatch, tmp_path, start):
    for name in ('ZLIB_EMAIL', 'ZLIB_PASSWORD', 'ZLIBRARY_EMAIL', 'ZLIBRARY_PASSWORD', 'ZLIBRARY_EAPI_DOMAIN'):
        monkeypatch.delenv(name, raising=False)
    file = tmp_path / 'quire_sources.json'
    shipped = Path(zlibrary_source.__file__).parents[1] / 'quire_sources.json'
    file.write_bytes(start + shipped.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
    (tmp_path / '.env').write_bytes(start + b'ZLIB_URL=https://example.org\r\nZLIB_EMAIL=me@example.org\r\nZLIB_PASSWORD="two words"\r\n')
    monkeypatch.setenv('QUIRE_CUSTOM_SOURCES_FILE', str(file))
    source = zlibrary_source.configured()
    assert source._env == {'ZLIBRARY_EMAIL': 'me@example.org', 'ZLIBRARY_PASSWORD': 'two words'} and not source._problem


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no process groups')
def test_nothing_keeps_running_after_a_timeout(tmp_path):
    note = tmp_path / 'pid'
    with pytest.raises(subprocess.TimeoutExpired):
        zlibrary_source._run(['/bin/sh', '-c', f'sleep 300 & echo $! > "{note}"; wait'], '', 1, dict(os.environ))
    end = time.monotonic() + 5
    with pytest.raises(ProcessLookupError):
        while time.monotonic() < end:
            os.kill(int(note.read_text()), 0)
            time.sleep(0.05)
