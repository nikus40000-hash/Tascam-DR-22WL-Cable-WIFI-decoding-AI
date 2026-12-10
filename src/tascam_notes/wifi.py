"""Экспериментальный Wi-Fi клиент Tascam DR-22WL (TCP 8010).

Протокол восстановлен сообществом openDR-Remote:
https://github.com/dtgriscom/openDR-Remote

Диктофон в режиме TO DEVICE создаёт точку доступа. По умолчанию он доступен
по адресу 192.168.1.1, порт 8010. Обмен — бинарные пакеты, начинающиеся с
ASCII "DR". Здесь реализованы только чтение списка файлов и скачивание:
удаление по Wi-Fi сознательно не поддерживается.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Self

DEFAULT_HOST = "192.168.1.1"
DEFAULT_PORT = 8010
HEADER_SIZE = 14

_CMD_HANDSHAKE = bytes.fromhex("4452204207000000000000000000")
_CMD_LIST = bytes.fromhex("4452404110000000000000000000")
_LONG_FLAG = 0x40
_TYPE_FILE_TABLE = 0x2010
_TYPE_FILE_DATA = 0x2032
_TYPE_STATUS = 0x2020


class WifiError(RuntimeError):
    """Ошибка протокола или соединения с диктофоном."""


@dataclass(frozen=True)
class WifiFile:
    index: int
    name: str
    size: int
    is_dir: bool = False
    recorded_at: datetime | None = None


@dataclass(frozen=True)
class FileChunk:
    sequence: int
    offset: int
    length: int
    data: bytes


def fat_datetime(date_raw: int, time_raw: int) -> datetime | None:
    """FAT-дата/время из таблицы файлов -> datetime."""
    year = 1980 + (date_raw >> 9)
    month = (date_raw >> 5) & 0x0F
    day = date_raw & 0x1F
    hour = time_raw >> 11
    minute = (time_raw >> 5) & 0x3F
    second = (time_raw & 0x1F) * 2
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def _is_usable_ipv4(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return (
        isinstance(address, ipaddress.IPv4Address)
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_unspecified
        and address.is_private
    )


def _local_ipv4_addresses() -> list[str]:
    """Локальные IPv4-адреса машины (без 127.* и 169.254.*)."""
    addresses: list[str] = []
    # UDP-connect не отправляет пакеты, но выбирает маршрут и локальный адрес.
    for target in ("192.168.1.1", "8.8.8.8", "1.1.1.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.2)
                sock.connect((target, 80))
                candidate = sock.getsockname()[0]
        except OSError:
            continue
        if _is_usable_ipv4(candidate):
            addresses.append(candidate)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = info[4][0]
            if _is_usable_ipv4(candidate):
                addresses.append(candidate)
    except OSError:
        pass
    return list(dict.fromkeys(addresses))


def _default_gateways() -> list[str]:
    """Шлюз по умолчанию: в режиме TO DEVICE это обычно сам диктофон."""
    if os.name == "nt":
        command = ["route", "print", "-4", "0.0.0.0"]
        pattern = re.compile(
            r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d{1,3}(?:\.\d{1,3}){3})",
            re.MULTILINE,
        )
    else:
        command = ["ip", "route", "show", "default"]
        pattern = re.compile(r"default\s+via\s+(\d{1,3}(?:\.\d{1,3}){3})")
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            timeout=4,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    text = result.stdout.decode("utf-8", errors="replace")
    if not text:
        text = result.stdout.decode("cp866", errors="replace")
    return list(dict.fromkeys(pattern.findall(text)))


def _subnet_hosts(address: str) -> Iterator[str]:
    try:
        network = ipaddress.ip_network(f"{address}/24", strict=False)
    except ValueError:
        return
    for host in network.hosts():
        yield str(host)


def candidate_hosts(
    preferred: str | None = None, *, scan_subnet: bool = True
) -> list[str]:
    """Адреса для автопоиска: сохранённый, шлюз, стандартный и подсеть /24."""
    candidates: list[str] = []

    def add(host: str | None) -> None:
        value = (host or "").strip()
        if value and value.lower() != "auto" and value not in candidates:
            candidates.append(value)

    add(preferred)
    for gateway in _default_gateways():
        add(gateway)
    add(DEFAULT_HOST)
    if scan_subnet:
        for address in _local_ipv4_addresses():
            for host in _subnet_hosts(address):
                add(host)
    return candidates


def port_open(host: str, port: int = DEFAULT_PORT, *, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def build_handshake() -> bytes:
    return _CMD_HANDSHAKE


def build_list_request() -> bytes:
    return _CMD_LIST


def build_download_request(index: int) -> bytes:
    if not 1 <= index <= 0x7FFF:
        raise ValueError(f"Некорректный индекс файла: {index}")
    packet = bytearray(bytes.fromhex("4452404130000000000000000000"))
    packet[6:8] = index.to_bytes(2, "big")
    return bytes(packet)


def parse_file_table(payload: bytes, expected: int | None = None) -> list[WifiFile]:
    """Разбирает полезную нагрузку пакета 0x2010 (одного или склеенного)."""
    files: list[WifiFile] = []
    pos = 0
    limit = expected if expected is not None else 10_000
    while pos + 10 <= len(payload) and len(files) < limit:
        # Индекс — 15 бит, старший бит означает «папка». Так индексы
        # не ограничены 255 файлами.
        raw_index = int.from_bytes(payload[pos : pos + 2], "big")
        is_dir = bool(raw_index & 0x8000)
        index = raw_index & 0x7FFF
        date_raw = int.from_bytes(payload[pos + 2 : pos + 4], "big")
        time_raw = int.from_bytes(payload[pos + 4 : pos + 6], "big")
        size = int.from_bytes(payload[pos + 6 : pos + 10], "big")
        name_start = pos + 10
        name_end = payload.find(b"\x00\x0d", name_start)
        if name_end < 0:
            break
        raw_name = payload[name_start:name_end]
        try:
            name = raw_name.decode("utf-16-le").strip()
        except UnicodeDecodeError:
            name = raw_name.decode("utf-16-le", errors="replace").strip()
        pos = name_end + 2
        if not name:
            continue
        files.append(
            WifiFile(
                index=index,
                name=name,
                size=size,
                is_dir=is_dir,
                recorded_at=fat_datetime(date_raw, time_raw),
            )
        )
    return files


def parse_header(header: bytes) -> tuple[bool, int, int]:
    """Возвращает (длинный_пакет, тип, длина_полезной_нагрузки).

    У коротких пакетов поля длины нет: байты 12–13 — это данные (например,
    счётчик времени). Поэтому для них длина всегда 0.
    """
    if len(header) < HEADER_SIZE or header[:2] != b"DR":
        raise WifiError("Получен пакет без сигнатуры DR")
    is_long = bool(header[2] & _LONG_FLAG)
    packet_type = int.from_bytes(header[3:5] if is_long else header[2:4], "big")
    length = int.from_bytes(header[12:14], "big") if is_long else 0
    return is_long, packet_type, length


def parse_data_chunk(header: bytes, data: bytes) -> FileChunk:
    """Разбирает заголовок пакета 0x2032."""
    if len(header) < HEADER_SIZE:
        raise WifiError("Короткий заголовок пакета с данными")
    return FileChunk(
        sequence=header[5],
        offset=int.from_bytes(header[6:10], "big"),
        length=int.from_bytes(header[12:14], "big"),
        data=data,
    )


class WifiClient:
    """Минимальный клиент: список файлов и скачивание по индексу."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = 15.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._socket: socket.socket | None = None

    def __enter__(self) -> Self:
        self.connect()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def connect(self) -> None:
        if self._socket is not None:
            return
        try:
            sock = socket.create_connection((self.host, self.port), timeout=5)
        except OSError as exc:
            raise WifiError(
                f"Не удалось подключиться к {self.host}:{self.port}. "
                "Проверьте, что ПК подключён к Wi-Fi диктофона (режим TO DEVICE) "
                "и адрес в --host."
            ) from exc
        sock.settimeout(self.timeout)
        self._socket = sock

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None

    def probe(self, timeout: float = 3.0) -> bool:
        """Проверяет, что по адресу отвечает диктофон (пакеты ``DR``)."""
        try:
            self.connect()
            self.timeout = timeout
            if self._socket is not None:
                self._socket.settimeout(timeout)
            self._send(build_handshake())
            header, _, _ = self._read_packet()
            return header[:2] == b"DR"
        except (WifiError, OSError):
            return False
        finally:
            self.close()

    # ------------------------------------------------------------------ socket
    def _recv_exact(self, size: int) -> bytes:
        assert self._socket is not None
        chunks: list[bytes] = []
        remaining = size
        while remaining:
            try:
                chunk = self._socket.recv(remaining)
            except TimeoutError as exc:
                raise WifiError(
                    "Диктофон не прислал данные вовремя. "
                    "Проверьте Wi-Fi и повторите попытку."
                ) from exc
            if not chunk:
                raise WifiError("Соединение с диктофоном закрыто")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_packet(self) -> tuple[bytes, int, bytes]:
        header = self._recv_exact(HEADER_SIZE)
        _, packet_type, length = parse_header(header)
        body = self._recv_exact(length) if length else b""
        return header, packet_type, body

    def _send(self, packet: bytes) -> None:
        assert self._socket is not None
        self._socket.sendall(packet)

    def _drain(self) -> None:
        """Съедает автоматические status-пакеты после подключения."""
        assert self._socket is not None
        previous = self._socket.gettimeout()
        self._socket.settimeout(0.2)
        try:
            while True:
                try:
                    header = self._recv_exact(HEADER_SIZE)
                except WifiError:
                    break
                _, packet_type, length = parse_header(header)
                if length:
                    self._recv_exact(length)
                if packet_type not in (_TYPE_STATUS, 0x2022):
                    # Неожиданный пакет — не теряем его, но и не зацикливаемся.
                    break
        finally:
            self._socket.settimeout(previous)

    # ------------------------------------------------------------------ public
    def list_files(self) -> list[WifiFile]:
        self.connect()
        self._send(build_handshake())
        self._drain()
        self._send(build_list_request())

        payload = bytearray()
        expected: int | None = None
        files: list[WifiFile] = []
        while True:
            header, packet_type, body = self._read_packet()
            if packet_type != _TYPE_FILE_TABLE:
                if packet_type == _TYPE_STATUS:
                    continue
                raise WifiError(f"Неожиданный тип пакета: 0x{packet_type:04x}")
            if expected is None:
                count = int.from_bytes(header[6:10], "big")
                expected = count if 0 < count < 10_000 else None
            payload.extend(body)
            files = parse_file_table(bytes(payload), expected)
            if expected is not None and len(files) >= expected:
                break
            if expected is None and len(body) < 1300:
                # Последний фрагмент небольшой — вероятно, таблица закончилась.
                break
        return files

    def download(
        self,
        file: WifiFile,
        destination: Path,
        *,
        progress: Callable[[int, int], None] | None = None,
    ) -> Path:
        if file.is_dir:
            raise WifiError(f"{file.name} — папка, а не файл")
        if file.size <= 0:
            raise WifiError(f"Неизвестный размер файла {file.name}")

        self.connect()
        self._send(build_download_request(file.index))

        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".part")
        received = 0
        try:
            with temporary.open("wb") as handle:
                while received < file.size:
                    header, packet_type, body = self._read_packet()
                    if packet_type == _TYPE_STATUS:
                        continue
                    if packet_type != _TYPE_FILE_DATA:
                        raise WifiError(
                            f"Неожиданный тип пакета при скачивании: 0x{packet_type:04x}"
                        )
                    chunk = parse_data_chunk(header, body)
                    if not chunk.data:
                        continue
                    if chunk.offset > received:
                        raise WifiError(
                            f"Пропуск данных: ожидалось {received}, "
                            f"пришло смещение {chunk.offset}"
                        )
                    handle.seek(chunk.offset)
                    handle.write(chunk.data)
                    received = max(received, chunk.offset + len(chunk.data))
                    if progress:
                        progress(min(received, file.size), file.size)
            if received < file.size:
                raise WifiError(
                    f"Файл скачан не полностью: {received} из {file.size} байт"
                )
            if temporary.stat().st_size < file.size:
                raise WifiError(
                    f"Размер файла меньше ожидаемого: "
                    f"{temporary.stat().st_size} < {file.size}"
                )
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination


def discover_devices(
    preferred: str | None = None,
    *,
    port: int = DEFAULT_PORT,
    timeout: float = 0.35,
    max_workers: int = 64,
    verify: bool = True,
) -> list[str]:
    """Ищет диктофон в локальной сети и возвращает подходящие адреса.

    Сначала проверяются сохранённый адрес, шлюз и стандартный 192.168.1.1.
    Если там никого нет — адреса подсети /24. Открытые порты 8010
    дополнительно проверяются рукопожатием DR, чтобы не принять за диктофон
    случайный сервис. Поиск прекращается на первом найденном диктофоне.
    """

    def scan(hosts: list[str]) -> tuple[list[str], list[str]]:
        if not hosts:
            return [], []
        workers = max(1, min(max_workers, len(hosts)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            opened = list(
                pool.map(lambda host: port_open(host, port, timeout=timeout), hosts)
            )
        open_hosts = [host for host, is_open in zip(hosts, opened) if is_open]
        if not verify:
            return open_hosts, open_hosts
        verified = [
            host for host in open_hosts if WifiClient(host, port, timeout=3.0).probe()
        ]
        return verified, open_hosts

    prime = candidate_hosts(preferred, scan_subnet=False)
    verified, opened = scan(prime)
    if verified:
        return verified
    rest = [host for host in candidate_hosts(preferred) if host not in prime]
    rest_verified, rest_opened = scan(rest)
    if rest_verified:
        return rest_verified
    return opened + rest_opened


def resolve_host(
    host: str | None, port: int = DEFAULT_PORT, *, autodiscover: bool = True
) -> str:
    """Возвращает рабочий адрес диктофона.

    Если автопоиск включён, сохранённый адрес сначала проверяется, а при
    неудаче выполняется поиск по сети. Раньше сохранённый по умолчанию
    ``192.168.1.1`` (домашний роутер) навсегда отключал автопоиск.
    """
    value = (host or "").strip()
    preferred = value if value and value.lower() != "auto" else None
    if preferred and not autodiscover:
        return preferred
    found = discover_devices(preferred, port=port)
    if found:
        return found[0]
    if preferred:
        raise WifiError(
            f"Сохранённый адрес {preferred}:{port} недоступен, "
            "и автопоиск не нашёл диктофон. "
            f"{network_summary()}. "
            "Подключите компьютер к Wi-Fi диктофона (режим TO DEVICE, "
            "SSID вида DR-22WL…) или укажите адрес вручную." + router_hint()
        )
    raise WifiError(
        "Диктофон не найден автоматически. "
        f"{network_summary()}. "
        "Подключите компьютер к Wi-Fi диктофона (режим TO DEVICE, "
        "SSID вида DR-22WL…) или укажите адрес вручную." + router_hint()
    )


def network_summary() -> str:
    """Короткая строка о текущих сетевых адресах — для диагностики."""
    addresses = _local_ipv4_addresses()
    gateways = _default_gateways()
    parts: list[str] = []
    if addresses:
        parts.append("адреса ПК: " + ", ".join(addresses))
    if gateways:
        parts.append("шлюз: " + ", ".join(gateways))
    return "; ".join(parts) if parts else "сетевые адреса не определены"


def router_hint() -> str:
    """Подсказка, если компьютер явно сидит на домашнем роутере."""
    for gateway in _default_gateways():
        if port_open(gateway, 80, timeout=0.4):
            return (
                " Судя по открытому веб-интерфейсу шлюза, это домашний "
                "роутер, а не диктофон — проверьте, к какой Wi-Fi сети "
                "подключён компьютер."
            )
    return ""


def list_wifi_files(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 15.0,
) -> list[WifiFile]:
    with WifiClient(host, port, timeout=timeout) as client:
        return client.list_files()


def download_wifi_file(
    file: WifiFile,
    destination: Path,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 15.0,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    with WifiClient(host, port, timeout=timeout) as client:
        return client.download(file, destination, progress=progress)
