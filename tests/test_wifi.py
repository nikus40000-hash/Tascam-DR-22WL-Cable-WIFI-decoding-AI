from __future__ import annotations

import socket
import socketserver
import threading
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tascam_notes.wifi import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    WifiClient,
    WifiError,
    WifiFile,
    build_download_request,
    build_handshake,
    build_list_request,
    candidate_hosts,
    discover_devices,
    fat_datetime,
    parse_data_chunk,
    parse_file_table,
    parse_header,
    port_open,
    resolve_host,
)


def make_entry(
    index: int,
    name: str,
    size: int = 0,
    *,
    is_dir: bool = False,
    date_raw: int = 0x467C,
    time_raw: int = 0x8CD8,
) -> bytes:
    flags = 0x8000 if is_dir else 0x0000
    return (
        (flags | index).to_bytes(2, "big")
        + date_raw.to_bytes(2, "big")
        + time_raw.to_bytes(2, "big")
        + size.to_bytes(4, "big")
        + name.encode("utf-16-le")
        + b"\x00\x0d"
    )


def table_packet(payload: bytes, count: int, sequence: int = 0) -> bytes:
    header = (
        b"DR"
        + bytes([0x40, 0x20, 0x10, sequence & 0xFF])
        + count.to_bytes(4, "big")
        + b"\x00\x00"
        + len(payload).to_bytes(2, "big")
    )
    return header + payload


def data_packet(payload: bytes, offset: int, sequence: int = 0) -> bytes:
    header = (
        b"DR"
        + bytes([0x40, 0x20, 0x32, sequence & 0xFF])
        + offset.to_bytes(4, "big")
        + b"\x00\x00"
        + len(payload).to_bytes(2, "big")
    )
    return header + payload


class WifiProtocolTest(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(DEFAULT_HOST, "192.168.1.1")
        self.assertEqual(DEFAULT_PORT, 8010)

    def test_request_builders(self) -> None:
        self.assertEqual(
            build_handshake(), bytes.fromhex("4452204207000000000000000000")
        )
        self.assertEqual(
            build_list_request(), bytes.fromhex("4452404110000000000000000000")
        )
        self.assertEqual(
            build_download_request(8),
            bytes.fromhex("4452404130000008000000000000"),
        )

    def test_fat_datetime(self) -> None:
        moment = fat_datetime(0x467C, 0x8CD8)
        self.assertEqual(moment, datetime(2015, 3, 28, 17, 38, 48))
        self.assertIsNone(fat_datetime(0, 0))

    def test_parse_file_table(self) -> None:
        payload = (
            make_entry(1, "DR22_0000", is_dir=True)
            + make_entry(2, "150328_0012.wav", 123456)
            + make_entry(3, "150328_0013.wav", 789)
        )
        files = parse_file_table(payload)
        self.assertEqual(len(files), 3)
        self.assertTrue(files[0].is_dir)
        self.assertEqual(files[0].name, "DR22_0000")
        self.assertEqual(files[1].index, 2)
        self.assertEqual(files[1].name, "150328_0012.wav")
        self.assertEqual(files[1].size, 123456)
        self.assertEqual(files[1].recorded_at, datetime(2015, 3, 28, 17, 38, 48))

    def test_index_above_255(self) -> None:
        payload = make_entry(300, "150328_0300.wav", 10)
        files = parse_file_table(payload)
        self.assertEqual(files[0].index, 300)
        self.assertFalse(files[0].is_dir)
        self.assertEqual(files[0].name, "150328_0300.wav")

    def test_parse_headers(self) -> None:
        header, packet_type, length = parse_header(table_packet(b"abc", 1))
        self.assertEqual((packet_type, length), (0x2010, 3))

        short = bytes.fromhex("4452202011010000001100004cf5")
        _, packet_type, length = parse_header(short)
        self.assertEqual((packet_type, length), (0x2020, 0))

        payload = b"hello"
        header = data_packet(payload, 100, sequence=7)
        _, packet_type, length = parse_header(header)
        self.assertEqual((packet_type, length), (0x2032, 5))
        chunk = parse_data_chunk(header, payload)
        self.assertEqual((chunk.sequence, chunk.offset, chunk.length), (7, 100, 5))
        self.assertEqual(chunk.data, payload)

    def test_bad_magic(self) -> None:
        with self.assertRaises(WifiError):
            parse_header(b"XX" + b"\x00" * 12)


class FakeDevice(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server = self.server
        assert isinstance(server, FakeDeviceServer)
        request = self.request
        request.settimeout(5)

        first = self._recv_exact(request, 14)
        if first[:4] == build_handshake()[:4]:
            request.sendall(b"DR\x20\x20" + bytes.fromhex("00000000000000000000"))
            first = self._recv_exact(request, 14)
        self.assert_is_list(first)

        payload = server.table_payload
        middle = len(payload) // 2
        request.sendall(table_packet(payload[:middle], server.count, 0))
        request.sendall(table_packet(payload[middle:], server.count, 1))

        try:
            download = self._recv_exact(request, 14)
        except (AssertionError, OSError):
            # Клиент закрыл соединение: ему больше ничего не нужно.
            return
        if download[:4] != build_download_request(server.file.index)[:4]:
            raise AssertionError("ожидался запрос скачивания")
        index = int.from_bytes(download[6:8], "big")
        if index != server.file.index:
            raise AssertionError(f"неверный индекс {index}")

        chunk_size = 7
        for sequence, offset in enumerate(range(0, len(server.data), chunk_size)):
            chunk = server.data[offset : offset + chunk_size]
            request.sendall(data_packet(chunk, offset, sequence))

    @staticmethod
    def assert_is_list(packet: bytes) -> None:
        if packet[:4] != build_list_request()[:4]:
            raise AssertionError(f"ожидался запрос списка, пришло {packet.hex()}")

    @staticmethod
    def _recv_exact(request: socket.socket, size: int) -> bytes:
        chunks: list[bytes] = []
        while size:
            chunk = request.recv(size)
            if not chunk:
                raise AssertionError("клиент закрыл соединение")
            chunks.append(chunk)
            size -= len(chunk)
        return b"".join(chunks)


class FakeDeviceServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, file: WifiFile, data: bytes) -> None:
        self.file = file
        self.data = data
        self.table_payload = make_entry(1, "DR22_0000", is_dir=True) + make_entry(
            file.index, file.name, file.size
        )
        self.count = 2
        super().__init__(("127.0.0.1", 0), FakeDevice)


class WifiClientTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = b"RIFF" + bytes(range(64)) + b"WAVEdata"
        self.file = WifiFile(2, "150328_0012.wav", len(self.data))
        self.server = FakeDeviceServer(self.file, self.data)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def test_list_and_download(self) -> None:
        with WifiClient("127.0.0.1", self.port, timeout=5) as client:
            files = client.list_files()
            self.assertEqual(len(files), 2)
            self.assertEqual(files[1].name, self.file.name)
            destination = self.root / self.file.name
            progress: list[tuple[int, int]] = []
            client.download(
                files[1],
                destination,
                progress=lambda done, total: progress.append((done, total)),
            )
        self.assertEqual(destination.read_bytes(), self.data)
        self.assertEqual(progress[-1], (len(self.data), len(self.data)))
        self.assertFalse((self.root / (self.file.name + ".part")).exists())


class HandshakeOnly(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(5)
        try:
            self.request.recv(14)
            self.request.sendall(b"DR\x20\x20" + bytes(10))
        except OSError:
            return


class DiscoveryTest(unittest.TestCase):
    def test_candidates_put_saved_host_first(self) -> None:
        hosts = candidate_hosts("10.9.8.7", scan_subnet=False)
        self.assertEqual(hosts[0], "10.9.8.7")
        self.assertIn(DEFAULT_HOST, hosts)
        self.assertNotIn("auto", hosts)
        # без повторов
        self.assertEqual(len(hosts), len(set(hosts)))

    def test_auto_is_ignored(self) -> None:
        self.assertNotIn("auto", candidate_hosts("auto", scan_subnet=False))

    def test_port_open_and_probe(self) -> None:
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), HandshakeOnly)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            self.assertTrue(port_open("127.0.0.1", port, timeout=2.0))
            with WifiClient("127.0.0.1", port, timeout=3) as client:
                self.assertTrue(client.probe())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertFalse(port_open("127.0.0.1", port, timeout=0.3))

    def test_resolve_explicit_host(self) -> None:
        with patch("tascam_notes.wifi.discover_devices", return_value=["192.0.2.10"]):
            self.assertEqual(resolve_host("192.0.2.10", DEFAULT_PORT), "192.0.2.10")
        self.assertEqual(
            resolve_host("192.0.2.10", DEFAULT_PORT, autodiscover=False),
            "192.0.2.10",
        )

    def test_saved_host_is_verified_and_discovery_falls_back(self) -> None:
        with patch(
            "tascam_notes.wifi.discover_devices", return_value=["192.0.2.20"]
        ) as discover:
            found = resolve_host("192.168.1.1", DEFAULT_PORT)
        self.assertEqual(found, "192.0.2.20")
        self.assertEqual(discover.call_args.args[0], "192.168.1.1")

    def test_resolve_reports_unreachable_saved_host(self) -> None:
        with (
            patch("tascam_notes.wifi.discover_devices", return_value=[]),
            self.assertRaisesRegex(WifiError, "Сохранённый адрес"),
        ):
            resolve_host("192.168.1.1", DEFAULT_PORT)

    def test_discover_verifies_handshake(self) -> None:
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), HandshakeOnly)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            with patch(
                "tascam_notes.wifi.candidate_hosts",
                lambda *args, **kwargs: ["127.0.0.1"],
            ):
                found = discover_devices(port=port, timeout=2.0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(found, ["127.0.0.1"])


if __name__ == "__main__":
    unittest.main()
