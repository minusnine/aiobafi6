# pylint: disable=protected-access, missing-class-docstring, missing-function-docstring, invalid-name

"""Tests for device."""

from __future__ import annotations

import asyncio
import socket
import time
import typing as t

import pytest

from . import wireutils
from .const import TCP_USER_TIMEOUT_MS
from .device import Device
from .discovery import PORT, Service
from .exceptions import DeviceUUIDMismatchError
from .proto import aiobafi6_pb2


@pytest.mark.asyncio
async def test_device_init_copies_service():
    s = Service(("127.0.0.1",), PORT)
    d = Device(s)
    assert s == d._service
    s.ip_addresses = ("127.0.0.2",)
    assert d._service.ip_addresses == ("127.0.0.1",)


@pytest.mark.asyncio
async def test_service_property_copies():
    d = Device(Service(("127.0.0.1",), PORT))
    s = d.service
    assert s == d._service
    s.ip_addresses = ("127.0.0.2",)
    assert d._service.ip_addresses == ("127.0.0.1",)


@pytest.mark.asyncio
async def test_service_property_read_only():
    d = Device(Service(("127.0.0.1",), PORT))
    with pytest.raises(AttributeError):
        d.service = Service(("127.0.0.2",), PORT)  # type: ignore


@pytest.mark.asyncio
async def test_has_auto_comfort():
    d = Device(Service(("127.0.0.1",), PORT))
    assert not d.has_auto_comfort

    d._properties.capabilities.has_comfort1 = False
    assert not d.has_auto_comfort

    d._properties.capabilities.ClearField("has_comfort1")
    d._properties.capabilities.has_comfort3 = False
    assert not d.has_auto_comfort

    d._properties.capabilities.has_comfort1 = False
    d._properties.capabilities.has_comfort3 = False
    assert not d.has_auto_comfort

    d._properties.capabilities.ClearField("has_comfort3")
    d._properties.capabilities.has_comfort1 = True
    assert not d.has_auto_comfort

    d._properties.capabilities.ClearField("has_comfort1")
    d._properties.capabilities.has_comfort3 = True
    assert not d.has_auto_comfort

    d._properties.capabilities.has_comfort1 = True
    d._properties.capabilities.has_comfort3 = True
    assert d.has_auto_comfort


@pytest.mark.asyncio
async def test_no_redundant_callback():
    d = Device(Service(("127.0.0.1",), PORT))
    d._available_fut.set_result(True)
    called = False

    def callback(_: Device):
        nonlocal called
        called = True

    d.add_callback(callback)
    root = aiobafi6_pb2.Root()  # pylint: disable=no-member
    prop = root.root2.query_result.properties.add()
    prop.speed = 1
    buf = root.SerializeToString()
    d._process_message(buf)
    assert d._properties.speed == 1
    assert called
    called = False
    d._process_message(buf)
    assert not called


@pytest.mark.asyncio
async def test_ignore_volatile_props():
    d = Device(Service(("127.0.0.1",), PORT), ignore_volatile_props=True)
    d._available_fut.set_result(True)
    called = False

    def callback(_: Device):
        nonlocal called
        called = True

    d.add_callback(callback)
    root = aiobafi6_pb2.Root()  # pylint: disable=no-member
    prop = root.root2.query_result.properties.add()
    prop.current_rpm = 42
    buf = root.SerializeToString()
    d._process_message(buf)
    assert d._properties.current_rpm == 42
    assert not called


@pytest.mark.asyncio
async def test_no_ignore_volatile_props():
    d = Device(Service(("127.0.0.1",), PORT), ignore_volatile_props=False)
    d._available_fut.set_result(True)
    called = False

    def callback(_: Device):
        nonlocal called
        called = True

    d.add_callback(callback)
    root = aiobafi6_pb2.Root()  # pylint: disable=no-member
    prop = root.root2.query_result.properties.add()
    prop.current_rpm = 42
    buf = root.SerializeToString()
    d._process_message(buf)
    assert d._properties.current_rpm == 42
    assert called


@pytest.mark.asyncio
async def test_cancel_between_connect_attempt():
    d = Device(
        Service(("127.0.0.1",), PORT),
        ignore_volatile_props=False,
        delay_between_connects_seconds=1,
    )
    except_context: t.Optional[dict[str, t.Any]] = None

    def exception_handler(_: t.Any, context: dict[str, t.Any]) -> None:
        nonlocal except_context
        except_context = context

    def cancel_fut(fut: asyncio.Future):
        fut.cancel()

    run_fut = d.async_run()
    loop = run_fut.get_loop()
    loop.set_exception_handler(exception_handler)
    loop.call_later(1.5, cancel_fut, run_fut)
    with pytest.raises(asyncio.CancelledError):
        await run_fut
    assert except_context is None
    run_fut = d.async_run()
    loop.call_later(1.5, cancel_fut, run_fut)
    with pytest.raises(asyncio.CancelledError):
        await d.async_wait_available()


@pytest.mark.asyncio
async def test_uuid_mismatch():
    d = Device(
        Service(("127.0.0.1",), PORT, uuid="A"),
        ignore_volatile_props=False,
        delay_between_connects_seconds=1,
    )
    run_fut = d.async_run()
    avail_fut = d.async_wait_available()
    root = aiobafi6_pb2.Root()  # pylint: disable=no-member
    prop = root.root2.query_result.properties.add()
    prop.name = "name"
    prop.model = "model"
    prop.firmware_version = "firmware_version"
    prop.mac_address = "mac_address"
    prop.dns_sd_uuid = "B"
    prop.capabilities.SetInParent()
    prop.ip_address = "ip_address"
    buf = root.SerializeToString()
    d._process_message(buf)
    with pytest.raises(DeviceUUIDMismatchError):
        await run_fut
    with pytest.raises(DeviceUUIDMismatchError):
        await avail_fut


def _make_full_properties_frame(
    uuid: str = "uuid-1",
    speed: int = 2,
    rpm: int = 100,
) -> bytes:
    root = aiobafi6_pb2.Root()  # pylint: disable=no-member
    prop = root.root2.query_result.properties.add()
    prop.name = "Main Bedroom Fan"
    prop.model = "Haiku"
    prop.firmware_version = "3.4.0"
    prop.mac_address = "AA:BB:CC:DD:EE:FF"
    prop.dns_sd_uuid = uuid
    prop.capabilities.has_light = True
    prop.ip_address = "127.0.0.1"
    prop.speed = speed
    prop.current_rpm = rpm
    return wireutils.serialize(root)


def _parse_frames(data: bytes) -> list[aiobafi6_pb2.Root]:
    frames: list[aiobafi6_pb2.Root] = []
    buf = bytearray(data)
    while len(buf) > 1:
        assert buf[0] == 0xC0
        end = buf.find(0xC0, 1)
        if end == -1:
            break
        raw = wireutils.remove_emulation_prevention(buf[1:end])
        msg = aiobafi6_pb2.Root()  # pylint: disable=no-member
        msg.ParseFromString(raw)
        frames.append(msg)
        buf = buf[end + 1 :]
    return frames


@pytest.mark.asyncio
async def test_tcp_keepalive_configured_on_connect():
    connected_evt = asyncio.Event()
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writers.append(writer)
        await reader.read(1024)
        writer.write(_make_full_properties_frame())
        await writer.drain()
        connected_evt.set()
        try:
            await reader.read(1024)
        except asyncio.CancelledError:
            pass

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0,
        delay_between_connects_seconds=1,
    )
    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        await asyncio.wait_for(connected_evt.wait(), timeout=2.0)
        assert dev._transport is not None
        sock = dev._transport.get_extra_info("socket")
        assert sock is not None
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0
        if hasattr(socket, "TCP_USER_TIMEOUT"):
            assert (
                sock.getsockopt(socket.IPPROTO_TCP, getattr(socket, "TCP_USER_TIMEOUT"))
                == TCP_USER_TIMEOUT_MS
            )
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_disconnect_and_reconnect_updates_availability_and_callbacks():
    """Verify availability flips False on drop and True on reconnect even if props unchanged."""
    connections: list[asyncio.StreamWriter] = []
    conn_count = 0
    second_conn_ready = asyncio.Event()

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal conn_count
        conn_count += 1
        current = conn_count
        connections.append(writer)
        data = await reader.read(1024)
        if not data:
            return
        # Return identical steady-state properties (only volatile rpm differs)
        writer.write(_make_full_properties_frame(speed=2, rpm=100 + current))
        await writer.drain()
        if current == 2:
            second_conn_ready.set()
        try:
            await reader.read(1024)
        except asyncio.CancelledError:
            pass

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0,
        ignore_volatile_props=True,
        delay_between_connects_seconds=0.05,
    )
    availability_transitions: list[bool] = []
    unavailable_evt = asyncio.Event()
    reconnected_evt = asyncio.Event()

    def on_update(device: Device) -> None:
        availability_transitions.append(device.available)
        if not device.available:
            unavailable_evt.set()
        elif unavailable_evt.is_set():
            reconnected_evt.set()

    dev.add_callback(on_update)
    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert dev.available is True
        assert availability_transitions == [True]

        # Drop first connection from server side.
        connections[0].close()
        await connections[0].wait_closed()

        await asyncio.wait_for(unavailable_evt.wait(), timeout=2.0)
        await asyncio.wait_for(second_conn_ready.wait(), timeout=2.0)
        await asyncio.wait_for(reconnected_evt.wait(), timeout=2.0)
        assert dev.available is True
        assert availability_transitions == [True, False, True]
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in connections:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_corrupt_protobuf_frame_aborts_and_recovers():
    """Verify malformed protobuf bytes abort transport cleanly without unhandled DecodeError."""
    conn_count = 0
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal conn_count
        conn_count += 1
        current = conn_count
        writers.append(writer)
        await reader.read(1024)
        if current == 1:
            writer.write(b"\xc0\xff\xff\xff\xff\x00\xc0")
            await writer.drain()
        else:
            writer.write(_make_full_properties_frame(speed=3))
            await writer.drain()
        try:
            await reader.read(1024)
        except asyncio.CancelledError:
            pass

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0,
        delay_between_connects_seconds=0.05,
    )
    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert dev.available is True
        assert dev.speed == 3
        assert conn_count == 2
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_query_timeout_aborts_silent_connection_and_reconnects():
    """Simulate a half-open socket that stops answering queries and ensure recovery."""
    conn_count = 0
    reconnected_evt = asyncio.Event()
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal conn_count
        conn_count += 1
        current = conn_count
        writers.append(writer)
        first_query = await reader.read(1024)
        if not first_query:
            return
        writer.write(_make_full_properties_frame(speed=current))
        await writer.drain()
        if current >= 2:
            reconnected_evt.set()
        while True:
            chunk = await reader.read(1024)
            if not chunk:
                break
            if current >= 2:
                writer.write(_make_full_properties_frame(speed=current))
                await writer.drain()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0.05,
        query_timeout_seconds=0.05,
        delay_between_connects_seconds=0.05,
    )
    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert dev.speed == 1
        await asyncio.wait_for(reconnected_evt.wait(), timeout=2.0)
        for _ in range(20):
            if dev.available and dev.speed == 2:
                break
            await asyncio.sleep(0.02)
        assert dev.available is True
        assert dev.speed == 2
        assert conn_count >= 2
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_commit_triggers_verification_query_and_recovers_dead_socket():
    """Verify a commit during a long query interval detects a dead connection promptly."""
    conn_count = 0
    reconnected_with_speed = asyncio.Event()
    received_commits: list[int] = []
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal conn_count
        conn_count += 1
        current = conn_count
        writers.append(writer)
        data = await reader.read(1024)
        if not data:
            return
        for frame in _parse_frames(data):
            if frame.root2.HasField("commit"):
                received_commits.append(frame.root2.commit.properties.speed)
        writer.write(_make_full_properties_frame(speed=2))
        await writer.drain()
        if current == 1:
            while await reader.read(1024):
                pass
        else:
            reconnected_with_speed.set()
            while True:
                more = await reader.read(1024)
                if not more:
                    break
                for frame in _parse_frames(more):
                    if frame.root2.HasField("commit"):
                        received_commits.append(frame.root2.commit.properties.speed)
                writer.write(_make_full_properties_frame(speed=5))
                await writer.drain()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=300,
        query_timeout_seconds=0.06,
        delay_between_connects_seconds=0.05,
    )
    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        # Issue commit on dead socket -> verification query times out -> aborts & reconnects.
        dev.speed = 5
        await asyncio.wait_for(reconnected_with_speed.wait(), timeout=2.0)
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert conn_count >= 2
        assert dev.available is True
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_commit_while_disconnected_wakes_backoff_and_replays_within_ttl():
    """Verify committing during reconnect backoff wakes connect early and replays recent commit."""
    accept_connections = False
    commit_received = asyncio.Event()
    committed_speeds: list[int] = []
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writers.append(writer)
        if not accept_connections:
            writer.close()
            await writer.wait_closed()
            return
        while True:
            data = await reader.read(1024)
            if not data:
                break
            for frame in _parse_frames(data):
                if frame.root2.HasField("commit"):
                    committed_speeds.append(frame.root2.commit.properties.speed)
                    commit_received.set()
                if frame.root2.HasField("query"):
                    writer.write(_make_full_properties_frame(speed=4))
                    await writer.drain()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0,
        delay_between_connects_seconds=30,
        connect_timeout_seconds=1.0,
    )
    run_fut = dev.async_run()
    try:
        # Let initial attempts fail, then push _next_connect_ts far out to simulate long backoff.
        await asyncio.sleep(0.1)
        assert dev._connect_timer is not None
        dev._connect_timer.cancel()
        dev._connect_timer = None
        dev._last_connect_attempt_ts = time.monotonic() - 5.0
        dev._next_connect_ts = time.monotonic() + 25.0
        dev._sched_connect_or_reset()

        accept_connections = True
        start = time.monotonic()
        dev.speed = 4

        await asyncio.wait_for(commit_received.wait(), timeout=2.0)
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert time.monotonic() - start < 2.0
        assert committed_speeds == [4]
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_expired_pending_commit_is_not_replayed():
    """Verify stale commits queued during a long outage expire safely instead of replaying later."""
    committed_speeds: list[int] = []
    queried_evt = asyncio.Event()
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writers.append(writer)
        data = await reader.read(1024)
        for frame in _parse_frames(data):
            if frame.root2.HasField("commit"):
                committed_speeds.append(frame.root2.commit.properties.speed)
            if frame.root2.HasField("query"):
                writer.write(_make_full_properties_frame(speed=1))
                await writer.drain()
                queried_evt.set()
        try:
            await reader.read(1024)
        except asyncio.CancelledError:
            pass

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("127.0.0.1",), port),
        query_interval_seconds=0,
        delay_between_connects_seconds=0.1,
    )
    dev.speed = 6
    dev._pending_commit_expires_ts = time.monotonic() - 1.0

    run_fut = dev.async_run()
    try:
        await asyncio.wait_for(queried_evt.wait(), timeout=2.0)
        await asyncio.wait_for(dev.async_wait_available(), timeout=2.0)
        assert not committed_speeds
    finally:
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_multi_ip_fallback_and_pending_wait_available():
    """Verify failed connect rotates to next Service IP while preserving async_wait_available."""
    attempted_hosts: list[str] = []
    writers: list[asyncio.StreamWriter] = []

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writers.append(writer)
        await reader.read(1024)
        writer.write(_make_full_properties_frame(speed=7))
        await writer.drain()
        try:
            await reader.read(1024)
        except asyncio.CancelledError:
            pass

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dev = Device(
        Service(("192.0.2.1", "127.0.0.1"), port),
        query_interval_seconds=0,
        delay_between_connects_seconds=0.05,
    )
    loop = asyncio.get_running_loop()
    orig_create_conn = loop.create_connection

    async def fake_create_connection(protocol_factory, host=None, port_arg=None, **kw):
        attempted_hosts.append(host)
        if host == "192.0.2.1":
            raise OSError("unreachable")
        return await orig_create_conn(protocol_factory, host, port_arg, **kw)

    dev._loop = t.cast(asyncio.AbstractEventLoop, loop)
    orig_attr = loop.create_connection
    loop.create_connection = fake_create_connection  # type: ignore[method-assign]
    run_fut = dev.async_run()
    wait_task = asyncio.create_task(dev.async_wait_available())
    try:
        await asyncio.wait_for(wait_task, timeout=2.0)
        assert attempted_hosts[:2] == ["192.0.2.1", "127.0.0.1"]
        assert dev.available is True
        assert dev.speed == 7
    finally:
        loop.create_connection = orig_attr  # type: ignore[method-assign]
        run_fut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_fut
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()
