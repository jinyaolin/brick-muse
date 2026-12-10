# Replacement for musegadget/ble_server.py on the TrimUI Brick.
#
# Upstream registers a GATT service with bluetoothd over D-Bus. That can't
# work here: the Brick's kernel is built without CONFIG_CRYPTO_USER_API_*, so
# its bluetoothd never offers org.bluez.GattManager1. This is a small GATT
# peripheral of its own instead: it advertises with HCI commands (hcitool)
# and serves ATT on the kernel's L2CAP socket for the LE attribute channel.
# bluetoothd must not be running while it serves (pair.sh sees to that).
#
# The class keeps upstream's interface, so pair.py uses it unchanged:
# BleServer(local_name, on_write, on_disconnect), mtu(), send_packets(),
# disconnect(), run(), stop().

from __future__ import annotations

import ctypes
import logging
import os
import select
import struct
import subprocess
import threading
import time
from typing import Callable

from musegadget.ble_framing import CHUNK_STAGGER_S, MAX_PACKET_BYTES

log = logging.getLogger(__name__)

SERVICE_UUID = "7fdd3d1c-38ea-46cf-8b46-314ecf5f240c"
RX_UUID = "4d593029-28a2-4a6e-a1f0-3c2d5e8f9b01"
TX_UUID = "d75dc4ca-7b2b-4e9c-8f0a-1d2e3f4a5b6c"

# Manufacturer data the apps read as the device's paired flag. 0xFFFF is the
# unassigned company id; the value is informational, not authenticated.
PAIRED_FLAG_COMPANY_ID = 0xFFFF

HCI_DEVICE = "hci0"
# What we offer in the MTU exchange. The Android app writes negotiated-3 bytes
# uncapped and Android refuses writes over 512, so stay well under that.
SERVER_MTU = 256
_DEFAULT_ATT_MTU = 23
# Until the phone exchanges MTUs, assume one large enough for full packets, as
# upstream does; phones running the Muse app negotiate at least that.
_ASSUMED_MTU = MAX_PACKET_BYTES + 3

# Linux Bluetooth socket constants (Python here is built without AF_BLUETOOTH).
_AF_BLUETOOTH = 31
_SOCK_SEQPACKET = 5
_BTPROTO_L2CAP = 0
_ATT_CID = 4
_BDADDR_LE_PUBLIC = 1

# ATT opcodes and errors.
_OP_ERROR = 0x01
_OP_MTU_REQ, _OP_MTU_RSP = 0x02, 0x03
_OP_FIND_INFO_REQ, _OP_FIND_INFO_RSP = 0x04, 0x05
_OP_FIND_BY_TYPE_REQ, _OP_FIND_BY_TYPE_RSP = 0x06, 0x07
_OP_READ_BY_TYPE_REQ, _OP_READ_BY_TYPE_RSP = 0x08, 0x09
_OP_READ_REQ, _OP_READ_RSP = 0x0A, 0x0B
_OP_READ_BLOB_REQ, _OP_READ_BLOB_RSP = 0x0C, 0x0D
_OP_READ_BY_GROUP_REQ, _OP_READ_BY_GROUP_RSP = 0x10, 0x11
_OP_WRITE_REQ, _OP_WRITE_RSP = 0x12, 0x13
_OP_NOTIFY = 0x1B
_OP_WRITE_CMD = 0x52
_ERR_INVALID_HANDLE = 0x01
_ERR_READ_NOT_PERMITTED = 0x02
_ERR_WRITE_NOT_PERMITTED = 0x03
_ERR_INVALID_PDU = 0x04
_ERR_NOT_SUPPORTED = 0x06
_ERR_INVALID_OFFSET = 0x07
_ERR_NOT_FOUND = 0x0A
_ERR_UNSUPPORTED_GROUP = 0x10

_PRIMARY_SERVICE = struct.pack("<H", 0x2800)
_CHARACTERISTIC = struct.pack("<H", 0x2803)
_CCCD = struct.pack("<H", 0x2902)

_libc = ctypes.CDLL(None, use_errno=True)


def _uuid16(value: int) -> bytes:
    return struct.pack("<H", value)


def _uuid128(text: str) -> bytes:
    return bytes.fromhex(text.replace("-", ""))[::-1]


def _hci(ogf: int, ocf: int, params: bytes) -> int:
    """Send one HCI command through hcitool; return its status byte (0 is success)."""
    args = ["hcitool", "-i", HCI_DEVICE, "cmd", f"0x{ogf:02x}", f"0x{ocf:04x}"]
    args += [f"{b:02x}" for b in params]
    out = subprocess.run(args, capture_output=True, text=True, timeout=10)
    if out.returncode != 0:
        raise RuntimeError(f"hcitool failed: {out.stderr.strip() or out.stdout.strip()}")
    # The last line is the Command Complete parameters: packets, opcode, status.
    event = out.stdout.strip().splitlines()[-1].split()
    return int(event[3], 16) if len(event) >= 4 else 0xFF


class _Attribute:
    __slots__ = ("handle", "type", "value", "readable")

    def __init__(self, handle: int, type_: bytes, value: bytes, readable: bool = True) -> None:
        self.handle, self.type, self.value, self.readable = handle, type_, value, readable


class BleServer:
    """Advertises the setup service and serves it; implements the setup Transport."""

    def __init__(
        self,
        local_name: str,
        on_write: Callable[[bytes], None],
        on_disconnect: Callable[[], None],
    ) -> None:
        self._local_name = local_name
        self._on_write = on_write
        self._on_disconnect = on_disconnect
        self._mtu = _ASSUMED_MTU
        self._att_mtu = _DEFAULT_ATT_MTU
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._listen_fd = -1
        self._conn_fd = -1
        self._notifying = False
        self._stop_r, self._stop_w = os.pipe()
        self._kick_r, self._kick_w = os.pipe()

        name = local_name.encode("utf-8")
        rx, tx = _uuid128(RX_UUID), _uuid128(TX_UUID)
        self._rx_handle, self._tx_handle, self._cccd_handle = 9, 11, 12
        self._attrs = [
            _Attribute(1, _PRIMARY_SERVICE, _uuid16(0x1800)),                           # Generic Access
            _Attribute(2, _CHARACTERISTIC, b"\x02" + _uuid16(3) + _uuid16(0x2A00)),
            _Attribute(3, _uuid16(0x2A00), name),                                       # Device Name
            _Attribute(4, _CHARACTERISTIC, b"\x02" + _uuid16(5) + _uuid16(0x2A01)),
            _Attribute(5, _uuid16(0x2A01), _uuid16(0)),                                 # Appearance
            _Attribute(6, _PRIMARY_SERVICE, _uuid16(0x1801)),                           # Generic Attribute
            _Attribute(7, _PRIMARY_SERVICE, _uuid128(SERVICE_UUID)),
            _Attribute(8, _CHARACTERISTIC, b"\x0c" + _uuid16(9) + rx),                  # write, write w/o rsp
            _Attribute(9, rx, b"", readable=False),
            _Attribute(10, _CHARACTERISTIC, b"\x12" + _uuid16(11) + tx),                # read, notify
            _Attribute(11, tx, b""),
            _Attribute(12, _CCCD, _uuid16(0)),
        ]
        self._by_handle = {a.handle: a for a in self._attrs}
        # (start, end, uuid) of each primary service.
        self._services = [(1, 5, _uuid16(0x1800)), (6, 6, _uuid16(0x1801)),
                          (7, 12, _uuid128(SERVICE_UUID))]

    # -- Transport --------------------------------------------------------------

    def mtu(self) -> int:
        with self._lock:
            return self._mtu

    def send_packets(self, packets: list[bytes]) -> None:
        for i, packet in enumerate(packets):
            if i:
                time.sleep(CHUNK_STAGGER_S)
            self._notify(packet)

    def disconnect(self, delay: float) -> None:
        timer = threading.Timer(delay, lambda: os.write(self._kick_w, b"x"))
        timer.daemon = True
        timer.start()

    # -- Lifecycle --------------------------------------------------------------

    def run(self) -> None:
        """Start advertising and serve until :meth:`stop`. Blocks."""
        self._listen_fd = self._listen()
        try:
            self._advertise(True)
            log.info("advertising as %s", self._local_name)
            self._serve()
        finally:
            self._drop_connection(notify=False)
            try:
                self._advertise(False)
            except Exception as err:
                log.warning("could not stop advertising: %s", err)
            os.close(self._listen_fd)
            self._listen_fd = -1

    def stop(self) -> None:
        try:
            os.write(self._stop_w, b"x")
        except OSError:
            pass

    # -- Advertising ------------------------------------------------------------

    def _advertise(self, on: bool) -> None:
        _hci(0x08, 0x000A, b"\x00")     # off first: the data can't change while on
        if not on:
            return
        adv = (b"\x02\x01\x06"
               + b"\x11\x07" + _uuid128(SERVICE_UUID)
               + b"\x04\xff" + _uuid16(PAIRED_FLAG_COMPANY_ID) + b"\x00")
        name = self._local_name.encode("utf-8")[:29]
        scan = bytes([len(name) + 1, 0x09]) + name
        steps = (
            # 100 ms interval, connectable undirected, public address, all channels.
            ("parameters", 0x0006, struct.pack("<HHBBB6sBB", 0xA0, 0xA0, 0, 0, 0, b"\0" * 6, 7, 0)),
            ("data", 0x0008, bytes([len(adv)]) + adv.ljust(31, b"\0")),
            ("scan response", 0x0009, bytes([len(scan)]) + scan.ljust(31, b"\0")),
            ("enable", 0x000A, b"\x01"),
        )
        for what, ocf, params in steps:
            status = _hci(0x08, ocf, params)
            if status:
                raise RuntimeError(f"setting advertising {what} failed (HCI status 0x{status:02x})")

    # -- Sockets ----------------------------------------------------------------

    def _listen(self) -> int:
        fd = _libc.socket(_AF_BLUETOOTH, _SOCK_SEQPACKET, _BTPROTO_L2CAP)
        if fd < 0:
            raise OSError(ctypes.get_errno(), "can't open a Bluetooth socket")
        # struct sockaddr_l2: family, psm, bdaddr (any), cid, bdaddr_type.
        addr = struct.pack("<HH6sHB", _AF_BLUETOOTH, 0, b"\0" * 6, _ATT_CID, _BDADDR_LE_PUBLIC) + b"\0"
        if _libc.bind(fd, addr, len(addr)) < 0 or _libc.listen(fd, 1) < 0:
            err = ctypes.get_errno()
            os.close(fd)
            raise OSError(err, f"can't listen for Bluetooth LE connections: {os.strerror(err)} "
                               "(is bluetoothd still running?)")
        return fd

    def _serve(self) -> None:
        while True:
            fds = [self._stop_r, self._kick_r, self._conn_fd if self._conn_fd >= 0 else self._listen_fd]
            ready, _, _ = select.select(fds, [], [])
            if self._stop_r in ready:
                return
            if self._kick_r in ready:
                os.read(self._kick_r, 16)
                if self._conn_fd >= 0:
                    self._drop_connection()
                    self._readvertise()
                continue
            if self._conn_fd < 0:
                fd = _libc.accept(self._listen_fd, None, None)
                if fd < 0:
                    log.warning("accept failed: %s", os.strerror(ctypes.get_errno()))
                    continue
                with self._lock:
                    self._conn_fd = fd
                    self._att_mtu = _DEFAULT_ATT_MTU
                    self._mtu = _ASSUMED_MTU
                    self._notifying = False
                    self._by_handle[self._cccd_handle].value = _uuid16(0)
                log.info("phone connected")
                continue
            try:
                pdu = os.read(self._conn_fd, 1024)
            except OSError:
                pdu = b""
            if not pdu:
                self._drop_connection()
                self._readvertise()
                continue
            try:
                self._handle_pdu(pdu)
            except Exception:
                log.exception("error handling an ATT request")

    def _readvertise(self) -> None:
        try:
            self._advertise(True)
        except Exception as err:
            log.warning("could not restart advertising: %s", err)

    def _drop_connection(self, notify: bool = True) -> None:
        with self._lock:
            fd, self._conn_fd = self._conn_fd, -1
            self._mtu = _ASSUMED_MTU
            self._notifying = False
        if fd < 0:
            return
        with self._write_lock:
            os.close(fd)
        log.info("phone disconnected")
        if notify:
            self._on_disconnect()

    def _send(self, pdu: bytes) -> None:
        with self._write_lock:
            fd = self._conn_fd
            if fd < 0:
                return
            try:
                os.write(fd, pdu)
            except OSError as err:
                log.warning("Bluetooth send failed: %s", err)

    def _notify(self, value: bytes) -> None:
        self._by_handle[self._tx_handle].value = bytes(value)
        with self._lock:
            notifying, limit = self._notifying, self._att_mtu - 3
        if notifying:
            self._send(bytes([_OP_NOTIFY]) + _uuid16(self._tx_handle) + bytes(value)[:limit])

    # -- ATT --------------------------------------------------------------------

    def _error(self, opcode: int, handle: int, code: int) -> None:
        self._send(struct.pack("<BBHB", _OP_ERROR, opcode, handle, code))

    def _in_range(self, start: int, end: int) -> list[_Attribute]:
        return [a for a in self._attrs if start <= a.handle <= end]

    def _handle_pdu(self, pdu: bytes) -> None:
        op = pdu[0]
        mtu = self._att_mtu

        if op == _OP_MTU_REQ and len(pdu) >= 3:
            client = struct.unpack_from("<H", pdu, 1)[0]
            self._send(struct.pack("<BH", _OP_MTU_RSP, SERVER_MTU))
            with self._lock:
                self._att_mtu = self._mtu = max(_DEFAULT_ATT_MTU, min(client, SERVER_MTU))
            log.info("ATT MTU %d", self._att_mtu)

        elif op == _OP_READ_BY_GROUP_REQ and len(pdu) in (7, 21):
            start, end = struct.unpack_from("<HH", pdu, 1)
            if pdu[5:] != _PRIMARY_SERVICE:
                return self._error(op, start, _ERR_UNSUPPORTED_GROUP)
            found = [s for s in self._services if start <= s[0] <= end]
            if not found:
                return self._error(op, start, _ERR_NOT_FOUND)
            size = len(found[0][2])
            body = b""
            for first, last, uuid in found:
                if len(uuid) != size or 2 + len(body) + 4 + size > mtu:
                    break
                body += struct.pack("<HH", first, last) + uuid
            self._send(bytes([_OP_READ_BY_GROUP_RSP, 4 + size]) + body)

        elif op == _OP_FIND_BY_TYPE_REQ and len(pdu) >= 7:
            start, end = struct.unpack_from("<HH", pdu, 1)
            if pdu[5:7] != _PRIMARY_SERVICE:
                return self._error(op, start, _ERR_NOT_FOUND)
            body = b"".join(struct.pack("<HH", first, last) for first, last, uuid in self._services
                            if start <= first <= end and uuid == pdu[7:])
            if not body:
                return self._error(op, start, _ERR_NOT_FOUND)
            self._send(bytes([_OP_FIND_BY_TYPE_RSP]) + body[:(mtu - 1) // 4 * 4])

        elif op == _OP_READ_BY_TYPE_REQ and len(pdu) in (7, 21):
            start, end = struct.unpack_from("<HH", pdu, 1)
            found = [a for a in self._in_range(start, end) if a.type == pdu[5:]]
            if not found:
                return self._error(op, start, _ERR_NOT_FOUND)
            if not found[0].readable:
                return self._error(op, found[0].handle, _ERR_READ_NOT_PERMITTED)
            size = min(len(found[0].value), mtu - 4, 253)
            body = b""
            for attr in found:
                if not attr.readable or len(attr.value) < size or 2 + len(body) + 2 + size > mtu:
                    break
                if len(attr.value) != len(found[0].value):
                    break
                body += _uuid16(attr.handle) + attr.value[:size]
            self._send(bytes([_OP_READ_BY_TYPE_RSP, 2 + size]) + body)

        elif op == _OP_FIND_INFO_REQ and len(pdu) == 5:
            start, end = struct.unpack_from("<HH", pdu, 1)
            found = self._in_range(start, end)
            if not found:
                return self._error(op, start, _ERR_NOT_FOUND)
            size = len(found[0].type)
            body = b""
            for attr in found:
                if len(attr.type) != size or 2 + len(body) + 2 + size > mtu:
                    break
                body += _uuid16(attr.handle) + attr.type
            self._send(bytes([_OP_FIND_INFO_RSP, 1 if size == 2 else 2]) + body)

        elif op in (_OP_READ_REQ, _OP_READ_BLOB_REQ) and len(pdu) >= 3:
            handle = struct.unpack_from("<H", pdu, 1)[0]
            offset = struct.unpack_from("<H", pdu, 3)[0] if op == _OP_READ_BLOB_REQ and len(pdu) >= 5 else 0
            attr = self._by_handle.get(handle)
            if attr is None:
                return self._error(op, handle, _ERR_INVALID_HANDLE)
            if not attr.readable:
                return self._error(op, handle, _ERR_READ_NOT_PERMITTED)
            if offset > len(attr.value):
                return self._error(op, handle, _ERR_INVALID_OFFSET)
            self._send(bytes([op + 1]) + attr.value[offset:offset + mtu - 1])

        elif op in (_OP_WRITE_REQ, _OP_WRITE_CMD) and len(pdu) >= 3:
            handle = struct.unpack_from("<H", pdu, 1)[0]
            value = pdu[3:]
            if handle == self._cccd_handle and len(value) == 2:
                with self._lock:
                    self._notifying = bool(value[0] & 1)
                self._by_handle[handle].value = value
                if self._notifying:
                    log.info("phone subscribed to responses")
            elif handle != self._rx_handle:
                if op == _OP_WRITE_REQ:
                    self._error(op, handle, _ERR_WRITE_NOT_PERMITTED if handle in self._by_handle
                                else _ERR_INVALID_HANDLE)
                return
            if op == _OP_WRITE_REQ:
                self._send(bytes([_OP_WRITE_RSP]))
            if handle == self._rx_handle:
                self._on_write(value)

        elif op & 0x40 or op in (0x1E, _OP_ERROR):
            pass    # a command, a confirmation or a stray response: nothing to answer
        elif op in (_OP_MTU_REQ, _OP_READ_BY_GROUP_REQ, _OP_FIND_BY_TYPE_REQ, _OP_READ_BY_TYPE_REQ,
                    _OP_FIND_INFO_REQ, _OP_READ_REQ, _OP_READ_BLOB_REQ, _OP_WRITE_REQ):
            self._error(op, 0, _ERR_INVALID_PDU)
        else:
            self._error(op, 0, _ERR_NOT_SUPPORTED)
