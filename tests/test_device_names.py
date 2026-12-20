"""Device names: kept by address in the settings, so a device that reconnects after a restart
shows its name, not only its Bluetooth address; a device known by its address reads its own."""
import asyncio

from simbici import config
from simbici.ble.devices import BleHeartRate, Metrics


def test_names_are_kept_passed_on_and_forgotten(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    import simbici.server as server

    calls = []

    async def connect(role, address, name="", ftp=200):
        calls.append((role, address, name))

    async def go():
        core = server.App(sim=False)
        monkeypatch.setattr(core.devices, "connect", connect)
        await core.command({"cmd": "connect", "role": "trainer", "address": "AA:BB", "name": "KICKR CORE"})
        await core.command({"cmd": "connect", "role": "hr", "address": "CC:DD", "name": "CC:DD"})   # no name known
        assert config.Settings.load().device_names == {"AA:BB": "KICKR CORE"}
        calls.clear()
        again = server.App(sim=False)            # the next start
        monkeypatch.setattr(again.devices, "connect", connect)
        await again.autoconnect()
        assert ("trainer", "AA:BB", "KICKR CORE") in calls and ("hr", "CC:DD", "") in calls
        await again.command({"cmd": "forget", "role": "trainer"})
        assert config.Settings.load().device_names == {}
    asyncio.run(go())


def test_remember_names_keeps_only_the_settings_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    import simbici.server as server
    core = server.App(sim=False)
    core.settings.trainer_address = "AA"
    assert core.remember_names({"AA": "Tacx Neo", "ZZ": "someone else's"}) is True
    assert core.settings.device_names == {"AA": "Tacx Neo"}
    assert core.remember_names({"AA": "Tacx Neo"}) is False
    assert core.remember_names({"AA": "AA"}) is False          # an address is not a name
    assert core.device_name("AA") == "Tacx Neo" and core.device_name("BB") == ""


class Client:
    def __init__(self, raw=None, fail=False):
        self.raw, self.fail, self.reads = raw, fail, 0

    async def read_gatt_char(self, uuid):
        self.reads += 1
        if self.fail:
            raise OSError("not permitted")
        return self.raw


def test_a_device_known_by_its_address_reads_its_name():
    dev = BleHeartRate(Metrics(), "CC:DD")
    asyncio.run(dev._learn_name(Client(bytearray(b"HRM-Pro:123\x00"))))
    assert dev.name == "HRM-Pro:123"
    other = BleHeartRate(Metrics(), "EE:FF")
    asyncio.run(other._learn_name(Client(fail=True)))         # hidden by the system: the address stays
    assert other.name == "EE:FF"
    named = BleHeartRate(Metrics(), "GG", "Polar H10")
    c = Client(b"x")
    asyncio.run(named._learn_name(c))
    assert named.name == "Polar H10" and c.reads == 0


def test_the_settings_form_cannot_change_the_names(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    import simbici.server as server
    assert "device_names" in server.App.SETTINGS_FILE_ONLY


def test_a_name_read_that_never_answers_gives_up():
    class Stuck:
        async def read_gatt_char(self, uuid):
            await asyncio.sleep(3600)

    dev = BleHeartRate(Metrics(), "CC:DD")

    async def go():
        import simbici.ble.devices as d
        real = asyncio.wait_for
        d.asyncio.wait_for = lambda aw, timeout: real(aw, 0.05)
        try:
            await dev._learn_name(Stuck())
        finally:
            d.asyncio.wait_for = real
    asyncio.run(go())
    assert dev.name == "CC:DD"
