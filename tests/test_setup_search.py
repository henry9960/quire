"""Finding programs, and the setup of Find books. test_search_for_real.py runs that setup for real."""
import hashlib
import io
import json
import os
import shutil
import ssl
import sys
import zipfile
from types import SimpleNamespace

import pytest

from quire import setup_search, tools


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """A Mac as an app opened from Finder sees it."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(tools, "PLACES", [p for p in tools.PLACES if p.startswith("~")])

    def put(folder, name="node"):
        file = tmp_path / folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("#!/bin/sh\n")
        file.chmod(0o755)
        return file
    return put


def same(found, file):
    return found is not None and os.path.samefile(found, file)


@pytest.mark.parametrize("folder", [".local/bin", ".volta/bin", ".nvm/versions/node/v22.1.0/bin", ".asdf/installs/nodejs/22.1.0/bin",
                                    ".local/share/mise/installs/node/22.1.0/bin", ".local/share/fnm/node-versions/v22.1.0/installation/bin",
                                    "Library/Application Support/fnm/node-versions/v22.1.0/installation/bin"])
def test_programs_are_found_where_a_mac_keeps_them(mac, folder):
    assert tools.find_program("node") is None
    program = mac(folder)
    assert same(tools.find_program("node"), program)


def test_the_path_comes_first_and_the_newest_version_next(mac):
    mac(".nvm/versions/node/v9.11.2/bin")
    newest = mac(".nvm/versions/node/v22.10.0/bin")
    mac(".nvm/versions/node/v22.9.0/bin")
    assert same(tools.find_program("node"), newest)
    on_path = mac("bin")
    assert same(tools.find_program("node"), on_path)


def test_elsewhere_only_the_path_counts(mac, monkeypatch):
    mac(".local/bin")
    monkeypatch.setattr(sys, "platform", "linux")
    assert tools.find_program("node") is None


@pytest.mark.parametrize("cafile, given, wanted", [(None, None, True), ("there", None, False), (None, "own", False)])
def test_a_python_without_certificates_uses_the_macs(mac, monkeypatch, tmp_path, cafile, given, wanted):
    (tmp_path / "cert.pem").write_text("")
    (tmp_path / "certs").mkdir()
    monkeypatch.setattr(tools, "MAC_CERTIFICATES", tmp_path / "cert.pem")
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: SimpleNamespace(cafile=cafile, capath=str(tmp_path / "certs")))
    monkeypatch.setenv("SSL_CERT_FILE", given or "")
    tools.use_mac_certificates()
    assert os.environ["SSL_CERT_FILE"] == (str(tmp_path / "cert.pem") if wanted else given or "")


# -- the setup ----------------------------------------------------------------------------------------------------

@pytest.fixture
def computer(monkeypatch, tmp_path):
    """A computer with Node and uv, where the steps only say that they ran."""
    c = SimpleNamespace(programs={"node": "/x/node", "uv": "/x/uv", "npm": "/x/npm"}, versions={"/x/node": (22, 0, 0), "/x/uv": (0, 6, 0), "/own/node": (24, 24, 0), "/own/uv": (0, 14, 0)},
                        ran=[], works=[False, True], fetched=False)
    monkeypatch.setattr(setup_search, "find_program", c.programs.get)
    monkeypatch.setattr(setup_search, "version", c.versions.get)
    monkeypatch.setattr(setup_search, "run", lambda what, command, folder, env, share=0: c.ran.append(command))
    monkeypatch.setattr(setup_search, "fetch_program", lambda name: None)  # as on a computer nothing can be fetched for
    monkeypatch.setattr(setup_search, "ready", lambda node, env: ["search_books"] if c.works.pop(0) else [])
    monkeypatch.setattr(setup_search, "fetched", lambda: c.fetched)
    monkeypatch.setattr(setup_search, "APP", tmp_path)
    return c


def test_the_pinned_steps_run_in_order(computer, capsys):
    assert setup_search.main() == 0
    npm, uv, words = computer.ran
    assert npm[1:3] == ["ci", "--ignore-scripts"] and uv[1:4] == ["sync", "--frozen", "--no-dev"] and words[-2:] == ["punkt", "punkt_tab"]
    assert uv[uv.index("--no-install-package") + 1] == "zlibrary"
    assert "is set up" in capsys.readouterr().out


def test_an_interrupted_setup_goes_on_and_a_finished_one_is_left_alone(computer):
    computer.fetched = True
    assert setup_search.main() == 0 and [c[1] for c in computer.ran] == ["sync", "-c"]
    computer.ran.clear()
    computer.works, computer.programs["uv"] = [True], None
    assert setup_search.main() == 0 and not computer.ran


@pytest.mark.parametrize("name, has, says", [
    ("node", None, "Node.js 22 or newer is needed, and wasn't found. Get the LTS version from https://nodejs.org."),
    ("node", (20, 19, 1), "Node.js 22 or newer is needed. The one at /x/node is version 20.19.1. Get the LTS version"),
    ("node", (), "The one at /x/node doesn't start."),
    ("uv", None, "uv 0.6 or newer is needed, and wasn't found. See https://docs.astral.sh/uv/getting-started/installation/"),
    ("uv", (0, 5, 31), "uv 0.6 or newer is needed. The one at /x/uv is version 0.5.31. See https://docs.astral.sh/uv")])
def test_what_is_missing_or_too_old_is_said(computer, capsys, name, has, says):
    if has is None:
        computer.programs[name] = None
    else:
        computer.versions[f"/x/{name}"] = has
    assert setup_search.main() == 1 and not computer.ran
    assert says in capsys.readouterr().err


@pytest.mark.parametrize("has", [None, (0, 5, 0), ()])
def test_a_missing_or_old_program_is_fetched(computer, monkeypatch, has):
    asked = []
    monkeypatch.setattr(setup_search, "fetch_program", lambda name: asked.append(name) or f"/own/{name}")
    for name in ("node", "uv"):
        if has is None:
            computer.programs[name] = None
        else:
            computer.versions[f"/x/{name}"] = has
    assert setup_search.main() == 0 and asked == ["node", "uv"]
    assert computer.ran[1][0] == "/own/uv"


def test_without_the_internet_it_says_so(computer, monkeypatch, capsys):
    def offline(name):
        raise OSError("no address")
    monkeypatch.setattr(setup_search, "fetch_program", offline)
    computer.programs["node"] = None
    assert setup_search.main() == 1 and "Check your internet connection" in capsys.readouterr().err


def test_two_at_once_keep_out_of_each_others_way(computer):
    with setup_search.alone() as free:
        assert free and setup_search.main() == setup_search.BUSY and not computer.ran
    assert setup_search.main() == 0


def test_only_the_right_file_is_kept(monkeypatch, tmp_path):
    """The program comes out of its archive only when that has the expected SHA-256."""
    whole = io.BytesIO()
    with zipfile.ZipFile(whole, "w") as z:
        z.writestr("node-v1/node.exe", b"program")
        z.writestr("node-v1/npm.cmd", b"npm")
    given = tmp_path / "node.zip"
    given.write_bytes(whole.getvalue())
    monkeypatch.setattr(tools, "_home", lambda: tmp_path / "tools")
    row = ["1.0", "0" * 64, given.as_uri()]
    monkeypatch.setattr(tools, "_row", lambda name: tuple(row))
    with pytest.raises(OSError, match="isn't the file"):
        tools.fetch_program("node")
    assert not list((tmp_path / "tools").iterdir()) and tools.own_program("node") is None
    row[1] = hashlib.sha256(whole.getvalue()).hexdigest()
    seen = []
    found = tools.fetch_program("node", seen.append)
    assert seen[-1] == 1 and same(found, tmp_path / "tools" / "node-1.0" / "node.exe")
    assert [p.name for p in (tmp_path / "tools").iterdir()] == ["node-1.0"]


def test_every_kind_of_computer_has_its_programs():
    rows = [line.split() for line in tools.PROGRAMS.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
    assert {(r[0], r[2]) for r in rows} == {(p, c) for p in ("uv", "node") for c in ("windows", "mac-arm64", "mac-x86_64")}
    assert all(len(r) == 5 and len(r[3]) == 64 and r[1] in r[4] and r[4].startswith(("https://github.com/astral-sh/uv/", "https://nodejs.org/dist/")) for r in rows)


def test_a_step_that_fails_stops_the_setup(computer, monkeypatch, capsys):
    monkeypatch.undo()
    monkeypatch.setattr(setup_search, "find_node", lambda: sys.executable)
    monkeypatch.setattr(setup_search, "find_uv", lambda: sys.executable)
    monkeypatch.setattr(setup_search, "ready", lambda *_: [])
    monkeypatch.setattr(setup_search, "install", lambda node, uv, env: setup_search.run("1 of 1", [node, "-c", "raise SystemExit(3)"], None, env))
    assert setup_search.main() == 1
    assert "carries on where it stopped" in capsys.readouterr().err


def test_a_version_is_read_from_the_program():
    assert setup_search.version(sys.executable) == sys.version_info[:3]
    assert setup_search.version("no-such-program") == ()


def test_only_a_finished_download_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(setup_search, "HERE", tmp_path)
    shutil.copy(setup_search.Path(setup_search.__file__).parent / "integrations" / "zlibrary" / "package-lock.json", tmp_path)
    assert not setup_search.fetched()
    packages = json.loads((tmp_path / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    del packages[""]
    (tmp_path / "node_modules").mkdir()
    left = tmp_path / "node_modules" / ".package-lock.json"
    left.write_text(json.dumps({"packages": packages}))
    assert setup_search.fetched()
    packages.pop("node_modules/zlibrary-mcp")
    left.write_text(json.dumps({"packages": packages}))
    assert not setup_search.fetched()
