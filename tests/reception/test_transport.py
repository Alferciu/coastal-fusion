from concurrent.futures import ThreadPoolExecutor
import socket
import threading

import pytest

from coastal_fusion.transport import (
    FrameError, LENGTH_PREFIX, LocalTcpNetwork, MAX_FRAME_BYTES,
    TransportError, receive_payload, send_payload,
)


class FragmentedReader:
    def __init__(self, content, fragment_size=1):
        self.content = content
        self.fragment_size = fragment_size

    def recv(self, size):
        result = self.content[:min(size, self.fragment_size)]
        self.content = self.content[len(result):]
        return result


def test_fragmented_and_consecutive_frames():
    messages = [b"registration", b"status", b"detection" * 300]
    wire = b"".join(LENGTH_PREFIX.pack(len(message)) + message for message in messages)
    reader = FragmentedReader(wire, 1)
    assert [receive_payload(reader) for _ in messages] == messages
    assert reader.content == b""


@pytest.mark.parametrize("size", [0, MAX_FRAME_BYTES + 1, 2**32 - 1])
def test_invalid_lengths_fail_before_reading_body(size):
    with pytest.raises(FrameError):
        receive_payload(FragmentedReader(LENGTH_PREFIX.pack(size)))


@pytest.mark.parametrize("wire", [b"\x01", LENGTH_PREFIX.pack(10) + b"short"])
def test_partial_header_or_body_is_explicit_failure(wire):
    with pytest.raises(TransportError, match="missing"):
        receive_payload(FragmentedReader(wire))


def test_send_uses_little_endian_and_rejects_empty_payload():
    class Writer:
        def sendall(self, data):
            self.data = data
    writer = Writer()
    send_payload(writer, b"x" * 256)
    assert writer.data[:4] == b"\x00\x01\x00\x00"
    with pytest.raises(FrameError):
        send_payload(writer, b"")
    with pytest.raises(FrameError):
        send_payload(writer, b"1234", max_frame_bytes=3)


def test_actual_socket_fragmented_frames():
    # Python's Windows socketpair fallback performs an unbounded accept; use
    # explicit loopback TCP with a technical timeout on every operation.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        sender = socket.create_connection(listener.getsockname(), timeout=2)
        try:
            receiver, _ = listener.accept()
        except BaseException:
            sender.close()
            raise
    messages = [b"one", b"two" * 100]
    wire = b"".join(LENGTH_PREFIX.pack(len(message)) + message for message in messages)
    def write_fragments():
        with sender:
            for offset in range(0, len(wire), 3):
                sender.sendall(wire[offset:offset + 3])
    thread = threading.Thread(target=write_fragments)
    thread.start()
    with receiver:
        receiver.settimeout(2)
        assert [receive_payload(receiver) for _ in messages] == messages
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_persistent_concurrent_channels_and_acknowledgements():
    network = LocalTcpNetwork(["radar", "ais", "eoir"])
    with network:
        def exercise(source):
            for index in range(15):
                payload = f"{source}/observation/{index}".encode()
                assert network.transfer(source, payload) == payload
            ack = f"ack/{source}".encode()
            assert network.reply(source, ack) == ack
        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(exercise, network.source_ids))
        with pytest.raises(ValueError, match="Unknown"):
            network.transfer("unconfigured", b"x")
        with pytest.raises(FrameError):
            network.transfer("radar", b"")
    assert all(not thread.is_alive() for thread in network._threads)
    network.close()  # cleanup is idempotent
    with pytest.raises(TransportError, match="not open"):
        network.transfer("radar", b"after close")


def test_reader_errors_propagate_to_the_execution():
    with LocalTcpNetwork(["source"]) as network:
        # Deliberately corrupt the wire header to exercise the reader, rather
        # than only the sender's local argument checks.
        network._channels["source"].client.sendall(LENGTH_PREFIX.pack(0))
        with pytest.raises(TransportError, match="reader failed"):
            network.transfer("source", b"following frame")
