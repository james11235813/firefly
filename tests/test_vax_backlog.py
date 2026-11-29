"""The VAX-1030 port must drop the stale driver backlog on open, but keep live data."""
from sonicfire.devices.vax1030 import drain_backlog


class FakePort:
    def __init__(self, chunks):
        self.chunks = list(chunks)      # what each successive read() returns
        self.timeout = 0.2
        self.reset = 0

    def reset_input_buffer(self):
        self.reset += 1

    def read(self, n):
        return self.chunks.pop(0) if self.chunks else b""


def test_drains_until_live_rate_and_restores_timeout():
    port = FakePort([b"x" * 4096, b"x" * 4096, b"x" * 3000, b"y" * 29, b"live"])
    drain_backlog(port)
    assert port.reset == 1
    assert port.chunks == [b"live"]          # stopped at the first live-rate read, live data kept
    assert port.timeout == 0.2


def test_quiet_port_returns_at_once():
    port = FakePort([])
    drain_backlog(port)
    assert port.timeout == 0.2
