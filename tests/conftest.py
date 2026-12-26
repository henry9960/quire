"""No test may reach a device that happens to be plugged in, the internet, or what Quire keeps for the person at this computer."""
import os

import pytest

from quire import mail, online, setup_search, sources, tools, zlibrary_source
from quire.devices import manager


@pytest.fixture(autouse=True)
def own_home(tmp_path_factory):
    """Fetched programs, the setup and the Z-Library login. Only the real setup, which is asked for by name, uses the real ones."""
    if os.environ.get("QUIRE_REAL_SETUP"):
        yield
        return
    monkeypatch = pytest.MonkeyPatch()  # its own, so that a test which undoes its changes keeps these
    home, kept = tmp_path_factory.mktemp("home"), {}
    (home / ".quire").mkdir()

    def refuse(name, progress=None):
        raise OSError("tests are offline")
    monkeypatch.setattr(tools, "_home", lambda: home / ".quire" / "tools")
    monkeypatch.setattr(setup_search, "LOCK", home / ".quire" / "search.lock")
    monkeypatch.setattr(setup_search, "fetch_program", refuse)
    monkeypatch.setattr(zlibrary_source, "LOGIN", home / ".quire" / "zlibrary.json")
    real = {n: getattr(mail, n) for n in ("save_password", "load_password", "forget_password")}
    vault = zlibrary_source.VAULT
    monkeypatch.setattr(mail, "save_password", lambda user, word, target=mail.TARGET: kept.update({target: word}) if target == vault else real["save_password"](user, word, target))
    monkeypatch.setattr(mail, "load_password", lambda target=mail.TARGET: kept.get(target) if target == vault else real["load_password"](target))
    monkeypatch.setattr(mail, "forget_password", lambda target=mail.TARGET: kept.pop(target, None) if target == vault else real["forget_password"](target))
    yield
    monkeypatch.undo()


@pytest.fixture(autouse=True)
def no_real_devices(monkeypatch):
    real = manager.DeviceManager.__init__

    def init(self, folders=lambda: [], interval=3.0, mtp=False, drives=False):
        real(self, folders, interval, mtp, drives)
    monkeypatch.setattr(manager.DeviceManager, "__init__", init)

    def offline(*_):
        raise OSError("tests are offline")
    monkeypatch.setattr(online, "_get", offline)
    outside = sources.Web.allow

    def allow(self, url):
        if self.home.hostname != "127.0.0.1":
            offline()
        outside(self, url)
    monkeypatch.setattr(sources.Web, "allow", allow)
