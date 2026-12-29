from __future__ import annotations

import base64
import binascii
import json
import struct
import zlib
from typing import Any

from hub.character_card import CardValidationError, normalize_card

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 8 * 1024 * 1024
MAX_CARD_BYTES = 1_048_576


class PngCardError(ValueError):
    pass


def _decompress_limited(payload: bytes) -> bytes:
    try:
        decompressor = zlib.decompressobj()
        expanded = decompressor.decompress(payload, MAX_CARD_BYTES + 1)
        if len(expanded) > MAX_CARD_BYTES or decompressor.unconsumed_tail:
            raise PngCardError("Embedded card is too large")
        expanded += decompressor.flush()
        if len(expanded) > MAX_CARD_BYTES:
            raise PngCardError("Embedded card is too large")
        return expanded
    except zlib.error as exc:
        raise PngCardError("Invalid compressed PNG text") from exc


def _decode_payload(payload: bytes) -> dict[str, Any]:
    if len(payload) > MAX_CARD_BYTES:
        raise PngCardError("Embedded card is too large")
    try:
        decoded = base64.b64decode(b"".join(payload.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PngCardError("Embedded card is not valid base64") from exc
    if len(decoded) > MAX_CARD_BYTES:
        raise PngCardError("Embedded card is too large")
    try:
        card = json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PngCardError("Embedded card is not valid JSON") from exc
    try:
        return normalize_card(card)
    except CardValidationError as exc:
        raise PngCardError(str(exc)) from exc


def _text_payload(kind: str, data: bytes) -> dict[str, Any] | None:
    try:
        if kind == b"tEXt":
            keyword, text = data.split(b"\x00", 1)
            if keyword not in {b"chara", b"ccv3"}:
                return None
            return _decode_payload(text)
        if kind == b"zTXt":
            keyword, rest = data.split(b"\x00", 1)
            if keyword not in {b"chara", b"ccv3"} or len(rest) < 1 or rest[0] != 0:
                return None
            return _decode_payload(_decompress_limited(rest[1:]))
        if kind == b"iTXt":
            keyword, rest = data.split(b"\x00", 1)
            if keyword not in {b"chara", b"ccv3"} or len(rest) < 2:
                return None
            compression_flag, compression_method = rest[0], rest[1]
            remainder = rest[2:]
            # language tag, translated keyword, then text
            _, remainder = remainder.split(b"\x00", 1)
            _, text = remainder.split(b"\x00", 1)
            if compression_flag == 1:
                if compression_method != 0:
                    return None
                text = _decompress_limited(text)
            return _decode_payload(text)
    except (ValueError, IndexError):
        return None
    return None


def extract_card_from_png(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_PNG_BYTES:
        raise PngCardError("PNG exceeds 8 MiB")
    if not data.startswith(PNG_SIGNATURE):
        raise PngCardError("Not a PNG file")
    offset = len(PNG_SIGNATURE)
    found: dict[str, Any] | None = None
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        end = offset + 8 + length
        if length > MAX_PNG_BYTES or end + 4 > len(data):
            raise PngCardError("Invalid PNG chunk length")
        payload = data[offset + 8 : end]
        expected = struct.unpack(">I", data[end : end + 4])[0]
        actual = binascii.crc32(kind + payload) & 0xFFFFFFFF
        if expected != actual:
            raise PngCardError("Invalid PNG chunk checksum")
        if kind == b"IEND":
            break
        if kind in {b"tEXt", b"zTXt", b"iTXt"}:
            card = _text_payload(kind, payload)
            if card is not None:
                found = card
                break
        offset = end + 4
    if found is None:
        raise PngCardError("PNG does not contain a chara character card")
    return found


def _make_chunk(kind: bytes, payload: bytes) -> bytes:
    crc = binascii.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def _chunk_keyword(kind: bytes, payload: bytes) -> bytes | None:
    if kind not in {b"tEXt", b"zTXt", b"iTXt"}:
        return None
    try:
        return payload.split(b"\x00", 1)[0]
    except ValueError:
        return None


def validate_png(data: bytes) -> tuple[int, int]:
    if not data or len(data) > MAX_PNG_BYTES:
        raise PngCardError("PNG is empty or too large")
    if not data.startswith(PNG_SIGNATURE):
        raise PngCardError("Not a PNG file")
    offset = len(PNG_SIGNATURE)
    first = True
    width = height = 0
    seen_iend = False
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        end = offset + 8 + length
        if end + 4 > len(data) or length > MAX_PNG_BYTES:
            raise PngCardError("Invalid PNG chunk length")
        payload = data[offset + 8 : end]
        expected = struct.unpack(">I", data[end : end + 4])[0]
        if (binascii.crc32(kind + payload) & 0xFFFFFFFF) != expected:
            raise PngCardError("Invalid PNG chunk checksum")
        if first:
            if kind != b"IHDR" or len(payload) < 13:
                raise PngCardError("PNG has no valid IHDR")
            width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
            if width < 1 or height < 1 or width > 4096 or height > 4096:
                raise PngCardError("PNG dimensions exceed 4096")
            if width * height > 16_000_000:
                raise PngCardError("PNG pixel count is too large")
            if bit_depth not in {8, 16} or color_type not in {2, 6}:
                raise PngCardError("Only 8/16-bit RGB/RGBA PNG avatars are supported")
            first = False
        if kind == b"IEND":
            seen_iend = True
            break
        offset = end + 4
    if first or not seen_iend:
        raise PngCardError("PNG is incomplete")
    return width, height


def embed_card_in_png(png: bytes, card: dict[str, Any]) -> bytes:
    validate_png(png)
    encoded = base64.b64encode(
        json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    if len(encoded) > MAX_CARD_BYTES:
        raise PngCardError("Embedded card is too large")
    text_chunk = _make_chunk(b"tEXt", b"chara\x00" + encoded)
    output = bytearray(PNG_SIGNATURE)
    offset = len(PNG_SIGNATURE)
    inserted = False
    while offset + 12 <= len(png):
        length = struct.unpack(">I", png[offset : offset + 4])[0]
        kind = png[offset + 4 : offset + 8]
        end = offset + 8 + length
        payload = png[offset + 8 : end]
        if kind == b"IEND" and not inserted:
            output.extend(text_chunk)
            inserted = True
        if _chunk_keyword(kind, payload) not in {b"chara", b"ccv3"}:
            output.extend(png[offset : end + 4])
        offset = end + 4
        if kind == b"IEND":
            break
    return bytes(output)


def placeholder_png(width: int = 512, height: int = 512) -> bytes:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend((34 + x // 12, 58 + y // 10, 92))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _make_chunk(b"IHDR", ihdr)
        + _make_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _make_chunk(b"IEND", b"")
    )
