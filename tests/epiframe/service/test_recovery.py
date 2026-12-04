import logging
from collections.abc import Callable
from datetime import timedelta

import pytest

from epiframe.core import system, wifi
from epiframe.core.wifi import LinkState
from epiframe.service.recovery import (
    MINUTE,
    REBOOT_AFTER,
    REBOOT_UPTIME,
    REBOOTING,
    RECOVERED,
    RESTARTING,
    ROUTER_OFFLINE,
    NetworkRecovery,
    RecoverySettings,
    System,
)

SETTINGS = RecoverySettings()  # on, after 10 minutes, no reboot
REBOOT = RecoverySettings(reboot=True)


class FakeSystem:
    def __init__(self) -> None:
        self.now = 1000.0
        self.state = LinkState.BROKEN
        self.uptime: timedelta | None = REBOOT_UPTIME
        self.actions: list[str] = []

    def link_state(self) -> LinkState:
        return self.state

    def restart_wifi(self, pause: Callable[[float], object]) -> bool:
        pause(1)
        self.actions.append("restart")
        return True

    def reboot(self) -> bool:
        self.actions.append("reboot")
        return True

    def system(self) -> System:
        return System(
            link_state=self.link_state,
            restart_wifi=self.restart_wifi,
            reboot=self.reboot,
            uptime=lambda: self.uptime,
            clock=lambda: self.now,
        )


@pytest.fixture
def fake() -> FakeSystem:
    return FakeSystem()


@pytest.fixture
def pauses() -> list[float]:
    return []


@pytest.fixture
def recovery(fake: FakeSystem, pauses: list[float]) -> NetworkRecovery:
    return NetworkRecovery(pauses.append, fake.system())


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def offline_for(
    recovery: NetworkRecovery,
    fake: FakeSystem,
    minutes: int,
    settings: RecoverySettings = SETTINGS,
) -> None:
    """The internet checks of ``minutes`` minutes without the connection."""
    for _ in range(minutes):
        recovery.check(False, settings)
        fake.now += MINUTE
    recovery.check(False, settings)


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def test_default_system() -> None:
    default = System()

    assert default.link_state is wifi.link_state
    assert default.restart_wifi is wifi.restart_wifi
    assert default.reboot is system.reboot
    assert default.uptime is system.uptime


def test_restarts_the_wifi_after_the_set_time(
    recovery: NetworkRecovery,
    fake: FakeSystem,
    pauses: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    recovery.check(True, SETTINGS)

    offline_for(recovery, fake, 9)
    assert fake.actions == []

    fake.now += MINUTE
    recovery.check(False, SETTINGS)
    assert fake.actions == ["restart"]
    assert pauses == [1]  # the Wi-Fi off / on pause of the service

    # again only after the same time
    offline_for(recovery, fake, 9)
    assert fake.actions == ["restart"]
    offline_for(recovery, fake, 1)
    assert fake.actions == ["restart", "restart"]
    assert messages(caplog) == [RESTARTING.format(10, 1), RESTARTING.format(20, 2)]


def test_recovered_connection(
    recovery: NetworkRecovery, fake: FakeSystem, caplog: pytest.LogCaptureFixture
) -> None:
    recovery.check(True, SETTINGS)
    offline_for(recovery, fake, 10)

    recovery.check(True, SETTINGS)

    assert messages(caplog)[-1] == RECOVERED.format(1)
    # a new outage counts from its start
    offline_for(recovery, fake, 9)
    assert fake.actions == ["restart"]


def test_nothing_before_the_connection_worked(
    recovery: NetworkRecovery, fake: FakeSystem
) -> None:
    offline_for(recovery, fake, 60)

    assert fake.actions == []

    # its first outage: counted from its start
    recovery.check(True, SETTINGS)
    offline_for(recovery, fake, 10)
    assert fake.actions == ["restart"]


def test_nothing_while_disabled(recovery: NetworkRecovery, fake: FakeSystem) -> None:
    recovery.check(True, SETTINGS)
    disabled = RecoverySettings(enabled=False)
    offline_for(recovery, fake, 60, disabled)

    assert fake.actions == []

    # once enabled: counted from then on
    offline_for(recovery, fake, 9)
    assert fake.actions == []
    offline_for(recovery, fake, 1)
    assert fake.actions == ["restart"]


def test_set_time(recovery: NetworkRecovery, fake: FakeSystem) -> None:
    recovery.check(True, SETTINGS)
    settings = RecoverySettings(minutes=1)

    offline_for(recovery, fake, 1, settings)

    assert fake.actions == ["restart"]


def test_nothing_while_the_wifi_works(
    recovery: NetworkRecovery, fake: FakeSystem, caplog: pytest.LogCaptureFixture
) -> None:
    fake.state = LinkState.WORKS
    recovery.check(True, SETTINGS)

    offline_for(recovery, fake, 20)

    assert fake.actions == []
    # checked again after the same time
    assert messages(caplog) == [ROUTER_OFFLINE, ROUTER_OFFLINE]


def test_nothing_without_wifi(
    recovery: NetworkRecovery, fake: FakeSystem, caplog: pytest.LogCaptureFixture
) -> None:
    fake.state = LinkState.NONE
    recovery.check(True, SETTINGS)

    offline_for(recovery, fake, 60)

    assert fake.actions == []
    assert messages(caplog) == []


def test_reboot_after_the_restarts(
    recovery: NetworkRecovery, fake: FakeSystem, caplog: pytest.LogCaptureFixture
) -> None:
    recovery.check(True, REBOOT)

    offline_for(recovery, fake, 10 * (REBOOT_AFTER + 1), REBOOT)

    assert fake.actions == ["restart"] * REBOOT_AFTER + ["reboot"]
    assert messages(caplog)[-1] == REBOOTING.format(REBOOT_AFTER)


def test_no_reboot_when_off(recovery: NetworkRecovery, fake: FakeSystem) -> None:
    recovery.check(True, SETTINGS)

    offline_for(recovery, fake, 10 * (REBOOT_AFTER + 1))

    assert fake.actions == ["restart"] * (REBOOT_AFTER + 1)


@pytest.mark.parametrize("uptime", [REBOOT_UPTIME - timedelta(seconds=1), None])
def test_no_reboot_soon_after_boot(
    recovery: NetworkRecovery, fake: FakeSystem, uptime: timedelta | None
) -> None:
    fake.uptime = uptime
    recovery.check(True, REBOOT)

    offline_for(recovery, fake, 10 * (REBOOT_AFTER + 1), REBOOT)

    # the Wi-Fi restarts go on instead
    assert fake.actions == ["restart"] * (REBOOT_AFTER + 1)
