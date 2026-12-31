"""Minimal FIT encoder for tests (file_id + record + session), with real FIT CRCs."""
import struct
from datetime import datetime

FIT_EPOCH = 631065600
_T = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
      0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def crc16(data: bytes, crc: int = 0) -> int:
    for b in data:
        tmp = _T[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _T[b & 0xF]
        tmp = _T[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _T[(b >> 4) & 0xF]
    return crc


def _definition(local, global_num, fields):
    out = bytes([0x40 | local, 0, 0]) + struct.pack("<H", global_num) + bytes([len(fields)])
    for num, size, base in fields:
        out += bytes([num, size, base])
    return out


def fit_ts(dt: datetime) -> int:
    return int(dt.timestamp()) - FIT_EPOCH


def build_fit(start: datetime, hrs: list[int], step_s: int = 1, calories: int = 50) -> bytes:
    body = b""
    body += _definition(0, 0, [(0, 1, 0x00), (1, 2, 0x84), (2, 2, 0x84), (4, 4, 0x86)])
    body += bytes([0x00]) + struct.pack("<BHHI", 4, 1, 3990, fit_ts(start))
    body += _definition(1, 20, [(253, 4, 0x86), (3, 1, 0x02)])
    for i, hr in enumerate(hrs):
        body += bytes([0x01]) + struct.pack("<IB", fit_ts(start) + i * step_s, hr)
    elapsed = len(hrs) * step_s
    body += _definition(2, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (5, 1, 0x00), (11, 2, 0x84)])
    body += bytes([0x02]) + struct.pack("<IIIBH", fit_ts(start) + elapsed, fit_ts(start), elapsed * 1000, 1, calories)
    header = struct.pack("<BBHI4s", 14, 0x10, 2132, len(body), b".FIT")
    header += struct.pack("<H", crc16(header))
    data = header + body
    return data + struct.pack("<H", crc16(data))
