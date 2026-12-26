"""No test may reach a device that happens to be plugged in, or the internet."""
import pytest

from quire import online, sources
from quire.devices import manager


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
