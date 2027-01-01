"""Persistent local TCP channels carrying four-byte little-endian frames.

Reader threads only frame bytes into private queues. transfer/reply wait until
the corresponding bytes have physically been read; the engine decides when a
scheduled reception exposes those bytes to its receiver and algorithms.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import queue
import socket
import struct
import threading


LENGTH_PREFIX = struct.Struct("<I")
MAX_FRAME_BYTES = 4 * 1024 * 1024
IO_TIMEOUT = 10.0


class TransportError(ConnectionError):
    pass


class FrameError(ValueError):
    pass


def _check_size(size, maximum):
    if not 0 < size <= maximum:
        raise FrameError(f"Frame length must be between 1 and {maximum} bytes.")


def send_payload(connection, payload, max_frame_bytes=MAX_FRAME_BYTES):
    if not isinstance(payload, bytes):
        raise FrameError("Frame payload must be bytes.")
    _check_size(len(payload), max_frame_bytes)
    connection.sendall(LENGTH_PREFIX.pack(len(payload)) + payload)


def receive_exact(connection, size):
    if size < 0:
        raise FrameError("Read size must not be negative.")
    buffer = bytearray()
    while len(buffer) < size:
        chunk = connection.recv(size - len(buffer))
        if not chunk:
            raise TransportError(f"TCP connection closed with {size - len(buffer)} frame bytes missing.")
        buffer.extend(chunk)
    return bytes(buffer)


def _finish_frame(connection, header, maximum):
    header += receive_exact(connection, LENGTH_PREFIX.size - len(header))
    size = LENGTH_PREFIX.unpack(header)[0]
    _check_size(size, maximum)
    return receive_exact(connection, size)


def receive_payload(connection, max_frame_bytes=MAX_FRAME_BYTES):
    return _finish_frame(connection, receive_exact(connection, LENGTH_PREFIX.size), max_frame_bytes)


@dataclass
class _Channel:
    client: socket.socket
    server: socket.socket
    to_server: queue.Queue = field(default_factory=queue.Queue)
    to_client: queue.Queue = field(default_factory=queue.Queue)
    send_lock: threading.Lock = field(default_factory=threading.Lock)
    reply_lock: threading.Lock = field(default_factory=threading.Lock)


class LocalTcpNetwork:
    def __init__(self, source_ids):
        self.source_ids = tuple(source_ids)
        if not self.source_ids or len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("TCP channels require a nonempty set of unique source IDs.")
        self._channels: dict[str, _Channel] = {}
        self._threads: list[threading.Thread] = []
        self._closing = threading.Event()
        self._started = False

    def __enter__(self):
        if self._started or self._closing.is_set():
            raise RuntimeError("TCP network cannot be opened more than once.")
        self._started = True
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(len(self.source_ids))
                listener.settimeout(IO_TIMEOUT)
                address = listener.getsockname()
                for index, source_id in enumerate(self.source_ids):
                    client = socket.create_connection(address, timeout=IO_TIMEOUT)
                    try:
                        server, _ = listener.accept()
                    except BaseException:
                        client.close()
                        raise
                    server.settimeout(IO_TIMEOUT)
                    client.settimeout(IO_TIMEOUT)
                    channel = _Channel(client, server)
                    self._channels[source_id] = channel
                    for side, connection, inbox in (("server", server, channel.to_server),
                                                    ("client", client, channel.to_client)):
                        thread = threading.Thread(target=self._reader, args=(connection, inbox),
                                                  name=f"sapient-{index}-{side}", daemon=True)
                        self._threads.append(thread)
                        thread.start()
            return self
        except BaseException:
            self.close()
            raise

    def _reader(self, connection, inbox):
        while not self._closing.is_set():
            try:
                # An idle channel may wait indefinitely. Once any header byte
                # arrives, socket timeouts make an incomplete frame fail.
                try:
                    first = connection.recv(LENGTH_PREFIX.size)
                except socket.timeout:
                    continue
                if not first:
                    raise TransportError("TCP peer closed the persistent channel.")
                payload = _finish_frame(connection, first, MAX_FRAME_BYTES)
                inbox.put(payload)
            except (OSError, ValueError) as error:
                if not self._closing.is_set():
                    inbox.put(error)
                return

    def _exchange(self, source_id, payload, reply):
        if not self._started or self._closing.is_set():
            raise TransportError("TCP network is not open.")
        try:
            channel = self._channels[source_id]
        except KeyError as error:
            raise ValueError("Unknown TCP source ID.") from error
        connection = channel.server if reply else channel.client
        inbox = channel.to_client if reply else channel.to_server
        lock = channel.reply_lock if reply else channel.send_lock
        with lock:
            try:
                send_payload(connection, payload)
                received = inbox.get(timeout=IO_TIMEOUT)
            except (OSError, queue.Empty) as error:
                raise TransportError("TCP frame transfer failed or exceeded its technical timeout.") from error
            if isinstance(received, BaseException):
                raise TransportError("TCP reader failed while receiving a frame.") from received
            return received

    def transfer(self, source_id, payload):
        return self._exchange(source_id, payload, reply=False)

    def reply(self, source_id, payload):
        return self._exchange(source_id, payload, reply=True)

    def close(self):
        self._closing.set()
        for channel in self._channels.values():
            for connection in (channel.client, channel.server):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                connection.close()
        for thread in self._threads:
            thread.join(timeout=IO_TIMEOUT)
        if any(thread.is_alive() for thread in self._threads):
            raise TransportError("A TCP reader did not stop during cleanup.")

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
