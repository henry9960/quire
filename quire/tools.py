"""Finding other programs, and a Mac's own list of certificates. Standard library only."""
from __future__ import annotations

import glob
import os
import re
import shutil
import ssl
import sys
from pathlib import Path

# Homebrew, nodejs.org and MacPorts, uv's own installer, then the Node version managers.
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "~/.local/bin", "~/.cargo/bin", "~/.volta/bin",
          "/opt/homebrew/opt/node*/bin", "/usr/local/opt/node*/bin", "~/.nvm/versions/node/*/bin",
          "~/.local/share/fnm/node-versions/*/installation/bin", "~/Library/Application Support/fnm/node-versions/*/installation/bin",
          "~/.local/share/mise/installs/node/*/bin", "~/.asdf/installs/nodejs/*/bin")
MAC_CERTIFICATES = Path("/etc/ssl/cert.pem")


def find_program(name: str) -> str | None:
    """Where a program is. One opened from Finder gets a PATH without most of what a person has installed."""
    found = shutil.which(name)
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
