"""Finding other programs, fetching the ones that are missing, and a Mac's own list of certificates. Standard library only."""
from __future__ import annotations

import glob
import hashlib
import os
import platform
import re
import shutil
import ssl
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

# Homebrew, nodejs.org and MacPorts, uv's own installer, then the Node version managers.
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "~/.local/bin", "~/.cargo/bin", "~/.volta/bin",
          "/opt/homebrew/opt/node*/bin", "/usr/local/opt/node*/bin", "~/.nvm/versions/node/*/bin",
          "~/.local/share/fnm/node-versions/*/installation/bin", "~/Library/Application Support/fnm/node-versions/*/installation/bin",
          "~/.local/share/mise/installs/node/*/bin", "~/.asdf/installs/nodejs/*/bin")
MAC_CERTIFICATES = Path("/etc/ssl/cert.pem")
PROGRAMS = Path(__file__).with_name("programs.txt")


def _row(name: str) -> tuple[str, str, str] | None:
    """The version, SHA-256 and address of a program Quire can fetch for this computer."""
    system = {"win32": "windows", "darwin": f"mac-{platform.machine()}"}.get(sys.platform)
    rows = (line.split() for line in PROGRAMS.read_text(encoding="utf-8").splitlines() if not line.startswith("#"))
    return next(((r[1], r[3], r[4]) for r in rows if (r[0], r[2]) == (name, system)), None)


def _home() -> Path:
    return Path.home() / ".quire" / "tools"


def own_program(name: str) -> str | None:
    """The copy Quire fetched for itself."""
    if not (row := _row(name)):
        return None
    folder = _home() / f"{name}-{row[0]}"
    return next((str(p) for p in (folder / f"{name}.exe", folder / "bin" / name, folder / name) if p.is_file()), None)


def fetch_program(name: str, progress=lambda fraction: None) -> str | None:
    """Fetch a program into Quire's own folder, once it is known to be the right file. None when there is none for this computer."""
    if not (row := _row(name)):
        return None
    version, digest, address = row
    use_mac_certificates()
    _home().mkdir(parents=True, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="new-", dir=_home())
    try:
        file, out, seen = Path(folder) / address.rsplit("/", 1)[1], Path(folder) / "out", hashlib.sha256()
        with urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": "Quire"}), timeout=30) as r, open(file, "wb") as f:
            size, got = int(r.headers.get("Content-Length") or 0), 0
            while chunk := r.read(1 << 18):
                f.write(chunk)
                seen.update(chunk)
                got += len(chunk)
                progress(got / size if size else 0)
        if seen.hexdigest() != digest:
            raise OSError(f"{file.name} isn't the file it should be")
        if file.suffix == ".zip":
            with zipfile.ZipFile(file) as z:
                z.extractall(out)
        else:
            with tarfile.open(file) as t:
                t.extractall(out, **({"filter": "tar"} if hasattr(tarfile, "tar_filter") else {}))  # a Mac's own Python is older
        inside, whole = list(out.iterdir()), _home() / f"{name}-{version}"
        shutil.rmtree(whole, ignore_errors=True)
        for again in range(20):
            try:
                (inside[0] if len(inside) == 1 and inside[0].is_dir() else out).replace(whole)
                break
            except PermissionError:  # Windows is still looking the new files over
                if again == 19:
                    raise
                time.sleep(0.5)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return own_program(name)


def find_program(name: str) -> str | None:
    """Where a program is. One opened from Finder gets a PATH without most of what a person has installed."""
    found = own_program(name) or shutil.which(name)
    if found or sys.platform != "darwin":
        return found
    return shutil.which(name, path=os.pathsep.join(_folders()))


def _folders() -> list[str]:
    """The usual places, with the newest version first where there are several."""
    out = []
    for place in PLACES:
        found = glob.glob(os.path.expanduser(place))
        out += sorted(found, key=lambda p: [int(n) for n in re.findall(r"\d+", p)], reverse=True)
    return out


def use_mac_certificates() -> None:
    """Python from python.org trusts no website on a Mac until a command that comes with it is run. Use the Mac's list then."""
    if sys.platform != "darwin" or os.environ.get("SSL_CERT_FILE") or not MAC_CERTIFICATES.is_file():
        return
    known = ssl.get_default_verify_paths()
    if not known.cafile and not (known.capath and any(Path(known.capath).iterdir())):
        os.environ["SSL_CERT_FILE"] = str(MAC_CERTIFICATES)
