import asyncio

from gymcore.hub import Client, Hub
from gymcore.latency import LatencyStats
from gymcore.preview import PreviewRelay

from fakes import FakeVision


class Socket:
    def __init__(self) -> None:
        self.sent: list = []
        self.gate = asyncio.Event()
        self.gate.set()

    async def send_text(self, text: str) -> None:
        await self.gate.wait()
        self.sent.append(text)

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)


async def test_a_slow_client_skips_stale_states():
    sock = Socket()
    client = Client(sock.send_text, sock.send_bytes)
    writer = asyncio.create_task(client.writer())
    sock.gate.clear()
    client.push_state("1")
    await asyncio.sleep(0.01)  # the writer is now stuck sending "1"
    client.push_state("2")
    client.push_state("3")
    sock.gate.set()
    await asyncio.sleep(0.01)
    assert sock.sent == ["1", "3"]
    client.close()
    await asyncio.wait_for(writer, 1)


async def test_previews_are_prefixed_and_only_for_wanted_cameras():
    sock = Socket()
    client = Client(sock.send_text, sock.send_bytes)
    writer = asyncio.create_task(client.writer())
    hub = Hub()
    hub.add(client)
    assert hub.wanted() == {"side"}
    hub.push_preview("front", b"\xff\xd8f")
    hub.push_preview("side", b"\xff\xd8s")
    await asyncio.sleep(0.01)
    assert sock.sent == [b"\x01\xff\xd8s"]
    client.cameras = ("front",)
    hub.push_preview("front", b"\xff\xd8f")
    await asyncio.sleep(0.01)
    assert sock.sent[-1] == b"\x02\xff\xd8f"
    hub.remove(client)
    assert hub.wanted() == set()
    client.close()
    await asyncio.wait_for(writer, 1)


async def test_a_dead_socket_ends_the_writer():
    async def broken(_):
        raise RuntimeError("closed")

    client = Client(broken, broken)
    writer = asyncio.create_task(client.writer())
    client.push_state("x")
    await asyncio.wait_for(writer, 1)
    assert client.closed


async def test_the_relay_forwards_changed_jpegs_while_active():
    fake, hub, sock = FakeVision(), Hub(), Socket()
    client = Client(sock.send_text, sock.send_bytes)
    hub.add(client)
    active = [True]
    relay = PreviewRelay(fake, hub, lambda: active[0])
    assert await relay.step() == 0  # nothing yet
    fake.jpegs["side"] = b"\xff\xd8a"
    assert await relay.step() == 1
    assert await relay.step() == 0  # unchanged
    fake.jpegs["side"] = b"\xff\xd8b"
    active[0] = False
    assert await relay.step() == 0
    active[0] = True
    fake.down = True
    assert await relay.step() == 0
    fake.down = False
    assert await relay.step() == 1


def test_latency_percentiles():
    stats = LatencyStats()
    assert stats.summary() == {"n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
    for ms in (100, 20, 30, 40, 50, 60, 70, 80, 90, 10, -5, 120_000):
        stats.add(ms)
    assert stats.summary() == {"n": 10, "p50_ms": 50.0, "p95_ms": 100.0, "max_ms": 100.0}
