"""MCP integration without live credentials or internet access."""
import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from quire import sources, zlibrary_source
from quire.jobs import Jobs
from quire.sources import Finder, Found, Web
from quire.util import QuireError
from quire.zlibrary_source import ZLibraryMCP


@pytest.fixture(autouse=True)
def without_a_session(monkeypatch, tmp_path):
    """This computer's own search program is never started."""
    monkeypatch.setattr(zlibrary_source, "SESSION", tmp_path / "none.py")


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


@pytest.mark.parametrize('code, message', [('html','HTML instead'), ('rate','429'), ('unavailable','503'), ('version','1.4.0'), ('blocked','browser check'), ('setup','sets itself up'), ('node','newer Node.js'), ('auth','email and password'), ('unreachable','blocking it'), ('link','another copy')])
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
    problem, = Finder(made()).search('Emma')['problems']
    assert 'sets itself up' in problem['message'] and problem['setup'] is True


def test_a_typed_login_is_used_at_once_and_comes_first(monkeypatch, tmp_path):
    for name in ('ZLIB_EMAIL', 'ZLIB_PASSWORD', 'ZLIBRARY_EMAIL', 'ZLIBRARY_PASSWORD'):
        monkeypatch.delenv(name, raising=False)
    shutil.copy(Path(zlibrary_source.__file__).parents[1] / 'quire_sources.json', tmp_path)
    monkeypatch.setenv('QUIRE_CUSTOM_SOURCES_FILE', str(tmp_path / 'quire_sources.json'))
    used = []
    def run(command, given, timeout, env):
        used.append((env.get('ZLIBRARY_EMAIL'), env.get('ZLIBRARY_PASSWORD')))
        return SimpleNamespace(returncode=0, stdout='{"ok": true, "data": {"books": []}}')
    monkeypatch.setattr(zlibrary_source, '_run', run)
    monkeypatch.setattr(zlibrary_source, 'find_program', lambda _: 'node')
    finder = Finder()
    assert finder.sources()[0].needs_login and 'needs your login' in finder.search('Emma')['problems'][0]['message'] and not used
    zlibrary_source.save_login(' me@example.org ', ' pass"%word! ')
    finder.reload()
    assert not finder.search('Emma')['problems'] and used == [('me@example.org', ' pass"%word! ')]
    assert 'word' not in zlibrary_source.LOGIN.read_text()
    monkeypatch.setenv('ZLIB_EMAIL', 'old@example.org')
    monkeypatch.setenv('ZLIB_PASSWORD', 'old')
    finder.reload()
    finder.search('Emma')
    assert used[-1][0] == 'me@example.org'
    zlibrary_source.forget_login()
    finder.reload()
    finder.search('Emma')
    assert used[-1] == ('old@example.org', 'old')


@pytest.mark.parametrize('email, password', [('', 'x'), ('me', 'x'), ('a b@c.d', 'x'), ('me@example.org', '')])
def test_half_a_login_is_not_saved(email, password):
    with pytest.raises(QuireError):
        zlibrary_source.save_login(email, password)
    assert not zlibrary_source.saved_email()


@pytest.mark.parametrize('code, state, says', [(0, 'done', ''), (1, 'failed', 'carries on where it stopped'), (2, 'failed', 'already being set up')])
def test_the_setup_runs_beside_quire(monkeypatch, tmp_path, code, state, says):
    (tmp_path / 'quire').mkdir()
    (tmp_path / 'quire' / '__init__.py').write_text('')
    (tmp_path / 'quire' / 'setup_search.py').write_text(f"print('@quire 0.35 its Python packages', flush=True)\nimport time; time.sleep(1); raise SystemExit({code})")
    monkeypatch.setattr(zlibrary_source.setup_search, 'APP', tmp_path)
    jobs = Jobs()
    job = jobs.start('setup', 'setup', 'Setting up', 1, zlibrary_source.set_up)
    seen = set()
    while job.state in ('waiting', 'running'):
        seen.add((job.current, job.view()['percent']))
        time.sleep(0.02)
    assert ('its Python packages', 35) in seen and job.state == state and says in job.error


def test_stopping_the_setup_stops_what_it_started(monkeypatch, tmp_path):
    (tmp_path / 'quire').mkdir()
    (tmp_path / 'quire' / '__init__.py').write_text('')
    beat = tmp_path / 'beat'
    inner = f"import time\nwhile True: open({str(beat)!r}, 'a').write('.'); time.sleep(0.05)"
    (tmp_path / 'quire' / 'setup_search.py').write_text(f"import subprocess, sys; subprocess.run([sys.executable, '-c', {inner!r}])")
    monkeypatch.setattr(zlibrary_source.setup_search, 'APP', tmp_path)
    job = Jobs().start('setup', 'setup', 'Setting up', 1, zlibrary_source.set_up)
    end = time.monotonic() + 20
    while not beat.exists():
        assert time.monotonic() < end
        time.sleep(0.05)
    job.cancel()
    while job.state == 'running':
        assert time.monotonic() < end
        time.sleep(0.05)
    size = beat.stat().st_size
    time.sleep(0.4)
    assert job.state == 'cancelled' and beat.stat().st_size == size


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


def test_searches_share_one_open_connection(monkeypatch, tmp_path):
    """The program is a stand-in: it says how often it was started, and ends when it is told to."""
    program, starts = tmp_path / 'session.py', tmp_path / 'starts'
    program.write_text(f"""
import json, os, sys
open({str(starts)!r}, 'a').write('x')
for line in sys.stdin:
    asked = json.loads(line)
    query = asked['args']['query']
    if query == 'end':
        sys.exit(1)
    if query != 'slow':
        print(json.dumps({{'id': asked['id'], 'ok': query != 'wrong', 'code': 'rate', 'data': {{'books': [], 'who': os.environ['ZLIBRARY_EMAIL']}}}}), flush=True)
""")
    monkeypatch.setattr(zlibrary_source, 'SESSION', program)
    monkeypatch.setattr(zlibrary_source.setup_search, 'PYTHON', Path(sys.executable))
    monkeypatch.setattr(zlibrary_source.setup_search, 'SERVER', tmp_path)
    monkeypatch.setattr(zlibrary_source, 'find_program', lambda _: 'node')
    monkeypatch.setattr(zlibrary_source, '_run', lambda *a: SimpleNamespace(returncode=0, stdout='{"ok": true, "data": {"books": [], "who": "bridge"}}'))
    one = made(env={'ZLIBRARY_EMAIL': 'a@example.org', 'ZLIBRARY_PASSWORD': 'x'})
    ask = lambda s, q: s._call('search', {'query': q})  # noqa: E731
    try:
        assert ask(one, 'Emma')['who'] == ask(one, 'Dune')['who'] == 'a@example.org' and starts.read_text() == 'x'
        with pytest.raises(QuireError, match='429'):
            ask(one, 'wrong')
        assert ask(made(env={'ZLIBRARY_EMAIL': 'b@example.org', 'ZLIBRARY_PASSWORD': 'x'}), 'Emma')['who'] == 'b@example.org'
        assert starts.read_text() == 'xx'
        assert ask(one, 'end')['who'] == 'bridge'  # it ended, so the search goes the longer way round
        assert ask(one, 'Emma')['who'] == 'a@example.org' and starts.read_text() == 'xxxx'
        kept = zlibrary_source._session
        with pytest.raises(subprocess.TimeoutExpired):
            kept.ask('search', {'query': 'slow'}, 0.3)
        assert not kept.open
    finally:
        zlibrary_source.shut_session()
    assert zlibrary_source._session is None


@pytest.mark.parametrize('said, code', [('ConnectError: [Errno 8] nodename nor servname provided, or not known', 'unreachable'), ('ConnectError: All connection attempts failed', 'unreachable'),
    ('ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed', 'unreachable'), ('ConnectTimeout: ', 'unreachable'), ('ReadTimeout: timed out', 'timeout'),
    ('RuntimeError: EAPI returned no download link for book 14031. Response: {}', 'link'), ("HTTPStatusError: Client error '404 Not Found' for url", 'link'),
    ('RuntimeError: EAPI login failed: {}', 'auth'), ("HTTPStatusError: Client error '400 Bad Request' for url 'https://example.org/eapi/user/login'", 'auth'),
    ("HTTPStatusError: Client error '429 Too Many Requests' for url 'https://example.org/eapi/user/login'", 'rate'), ('RuntimeError: DiamWall block page', 'blocked'), ('OSError: No such file', 'upstream')])
def test_what_went_wrong_is_told_apart(said, code):
    from quire.integrations.zlibrary import session
    name, _, words = said.partition(': ')
    error = type(name, (Exception,), {})(words)
    assert session.code_of(error) == code and session.kind_of(error) == name
    error.errno = 2
    assert session.kind_of(error) == f'{name} 2'


def test_another_address_is_used_when_the_usual_one_is_blocked(monkeypatch):
    from quire.integrations.zlibrary import session
    monkeypatch.delenv('ZLIBRARY_EAPI_DOMAIN', raising=False)
    first, second, third, *_ = session.ADDRESSES

    def found(working, wait=0):
        asked = []

        async def answers(a):
            asked.append(a)
            await asyncio.sleep(wait)
            return a in working
        return asyncio.run(session.address(answers)), asked
    assert found(session.ADDRESSES) == (first, [first])  # nobody else is asked
    assert found({third})[0] == third and found({second, third})[0] == second
    began = time.monotonic()
    assert found((), .2)[0] == first and time.monotonic() - began < 1  # all blocked: two waits, not seven
    monkeypatch.setenv('ZLIBRARY_EAPI_DOMAIN', ' my.example ')
    assert found(session.ADDRESSES) == ('my.example', [])


def test_the_advertised_address_that_answers_first_is_used():
    from quire.integrations.zlibrary import session

    def chosen(speeds, current='works.example'):
        async def answers(a):
            await asyncio.sleep(speeds[a])
            return speeds[a] > 0
        return asyncio.run(session.better(answers, [{'domain': a} for a in speeds], current))
    assert chosen({'slow.example': 30, 'closed.example': 0, 'quick.example': .05}) == 'quick.example'
    assert chosen({'closed.example': 0}) == chosen({}) == 'works.example'
    assert chosen({'quick.example': .05, 'works.example': 30}) == 'works.example'
