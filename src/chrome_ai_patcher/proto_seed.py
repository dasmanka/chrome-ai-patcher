"""Wire-level StoredSeedInfo protobuf & Zstandard codec for Chrome V2 seed files.

Schema reference (Chromium components/variations/proto/stored_seed_info.proto):
  1: optional string data
  2: optional string signature
  3: optional uint32 milestone
  4: optional int64  seed_date
  5: optional int64  client_fetch_time
  6: optional string session_country_code
  7: optional string permanent_country_code
  8: optional string permanent_version
  9: optional string session_geo_level1
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

SEED_FILENAMES = ("VariationsSeedV2", "VariationsSafeSeedV2")
COUNTRY_FIELD_NUMBERS = (6, 7)
FIELD_NAMES: dict[int, str] = {
    1: "data",
    2: "signature",
    3: "milestone",
    4: "seed_date",
    5: "client_fetch_time",
    6: "session_country_code",
    7: "permanent_country_code",
    8: "permanent_version",
    9: "session_geo_level1",
}


class SeedFormatError(ValueError):
    """Raised when a V2 seed file cannot be decompressed or parsed safely."""


def decompress_zstd(raw: bytes) -> bytes:
    """Decompress Zstandard bytes using stdlib (Python 3.14+) or `zstandard`."""
    try:
        from compression import zstd as std_zstd  # type: ignore[import-not-found]
    except ImportError:
        std_zstd = None
    if std_zstd is not None:
        try:
            return std_zstd.decompress(raw)
        except Exception as exc:
            raise SeedFormatError(f"Failed to decompress Zstandard seed: {exc}") from exc
    try:
        import zstandard  # type: ignore[import-not-found]
        dctx = zstandard.ZstdDecompressor()
        try:
            return dctx.decompress(raw)
        except zstandard.ZstdError:
            with dctx.stream_reader(raw) as reader:
                return reader.read()
    except ImportError as exc:
        raise RuntimeError(
            "Zstandard support requires Python 3.14+ or the `zstandard` package."
        ) from exc
    except Exception as exc:
        raise SeedFormatError(f"Failed to decompress Zstandard seed: {exc}") from exc


def compress_zstd(payload: bytes) -> bytes:
    """Compress bytes to Zstandard using stdlib (Python 3.14+) or `zstandard`."""
    try:
        from compression import zstd as std_zstd  # type: ignore[import-not-found]
        return std_zstd.compress(payload)
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdCompressor().compress(payload)
    except ImportError as exc:
        raise RuntimeError(
            "Zstandard support requires Python 3.14+ or the `zstandard` package."
        ) from exc


@dataclass(frozen=True)
class ProtoRecord:
    field_number: int
    wire_type: int
    raw_bytes: bytes
    payload: int | bytes


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    n = len(buf)
    while True:
        if pos >= n:
            raise SeedFormatError("Truncated protobuf varint")
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 70:
            raise SeedFormatError("Protobuf varint overflow")


def encode_varint(val: int) -> bytes:
    if val < 0:
        raise ValueError("Varint value must be non-negative")
    out = bytearray()
    while True:
        chunk = val & 0x7F
        val >>= 7
        if val:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            return bytes(out)


def encode_string_field(field_number: int, text: str) -> bytes:
    encoded = text.encode("utf-8")
    return encode_varint((field_number << 3) | 2) + encode_varint(len(encoded)) + encoded


def iter_proto_fields(buf: bytes) -> Iterator[ProtoRecord]:
    """Iterate top-level protobuf records while preserving exact raw slices."""
    pos = 0
    n = len(buf)
    while pos < n:
        start = pos
        tag, pos = read_varint(buf, pos)
        field_num, wire_type = tag >> 3, tag & 0x7
        if field_num == 0:
            raise SeedFormatError(f"Invalid protobuf field number 0 at offset {start}")
        if wire_type == 0:
            payload: int | bytes
            payload, pos = read_varint(buf, pos)
        elif wire_type == 1:
            if pos + 8 > n:
                raise SeedFormatError("Truncated 64-bit fixed protobuf field")
            payload = buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:
            length, pos = read_varint(buf, pos)
            if pos + length > n:
                raise SeedFormatError("Truncated length-delimited protobuf field")
            payload = buf[pos : pos + length]
            pos += length
        elif wire_type == 5:
            if pos + 4 > n:
                raise SeedFormatError("Truncated 32-bit fixed protobuf field")
            payload = buf[pos : pos + 4]
            pos += 4
        else:
            raise SeedFormatError(
                f"Unsupported protobuf wire type {wire_type} for field {field_num}"
            )
        yield ProtoRecord(field_num, wire_type, buf[start:pos], payload)


@dataclass(frozen=True)
class SeedPatchResult:
    changed: bool
    patched_proto: bytes
    before_session: str | None
    before_permanent: str | None
    after_session: str
    after_permanent: str
    added_fields: tuple[int, ...]


def summarize_seed_proto(buf: bytes) -> dict[str, object]:
    """Decode human-readable metadata from StoredSeedInfo protobuf bytes."""
    info: dict[str, object] = {}
    unknown_count = 0
    for rec in iter_proto_fields(buf):
        name = FIELD_NAMES.get(rec.field_number)
        if name is None:
            unknown_count += 1
            continue
        if rec.field_number in (1, 2) and isinstance(rec.payload, bytes):
            info[f"{name}_bytes"] = len(rec.payload)
        elif rec.wire_type == 2 and isinstance(rec.payload, bytes):
            info[name] = rec.payload.decode("utf-8", errors="replace")
        else:
            info[name] = rec.payload
    if unknown_count:
        info["unknown_fields"] = unknown_count
    return info


def patch_seed_proto(
    buf: bytes,
    country: str = "us",
    *,
    add_missing: bool = False,
) -> SeedPatchResult:
    """Update only fields 6 & 7 in StoredSeedInfo, preserving all other bytes."""
    if not buf:
        raise SeedFormatError("Empty StoredSeedInfo payload")
    country = country.strip().lower()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise ValueError(f"Country code must be a 2-letter ASCII ISO code, got: {country!r}")

    out = bytearray()
    non_country_before: list[bytes] = []
    seen: dict[int, list[str]] = {}
    changed = False

    for rec in iter_proto_fields(buf):
        if rec.field_number in COUNTRY_FIELD_NUMBERS:
            if rec.wire_type != 2 or not isinstance(rec.payload, bytes):
                raise SeedFormatError(
                    f"Unexpected wire type {rec.wire_type} for country field {rec.field_number}"
                )
            old_val = rec.payload.decode("utf-8", errors="replace")
            seen.setdefault(rec.field_number, []).append(old_val)
            if old_val != country:
                changed = True
                out.extend(encode_string_field(rec.field_number, country))
            else:
                out.extend(rec.raw_bytes)
        else:
            out.extend(rec.raw_bytes)
            non_country_before.append(rec.raw_bytes)

    added: list[int] = []
    if add_missing:
        for fnum in COUNTRY_FIELD_NUMBERS:
            if fnum not in seen:
                out.extend(encode_string_field(fnum, country))
                added.append(fnum)
                changed = True

    patched = bytes(out)
    # Strict verification: every non-country record must be byte-for-byte identical.
    non_country_after: list[bytes] = []
    after_vals: dict[int, list[str]] = {}
    for rec in iter_proto_fields(patched):
        if rec.field_number in COUNTRY_FIELD_NUMBERS and isinstance(rec.payload, bytes):
            after_vals.setdefault(rec.field_number, []).append(rec.payload.decode("utf-8"))
        else:
            non_country_after.append(rec.raw_bytes)
    if non_country_after != non_country_before:
        raise AssertionError("Integrity check failed: non-country protobuf bytes altered")

    return SeedPatchResult(
        changed=changed,
        patched_proto=patched,
        before_session=seen[6][-1] if 6 in seen else None,
        before_permanent=seen[7][-1] if 7 in seen else None,
        after_session=after_vals[6][-1] if 6 in after_vals else "",
        after_permanent=after_vals[7][-1] if 7 in after_vals else "",
        added_fields=tuple(added),
    )


def patch_seed_zstd_bytes(
    raw_zstd: bytes,
    country: str = "us",
    *,
    add_missing: bool = False,
) -> tuple[bytes, SeedPatchResult]:
    """Decompress, patch country fields, recompress, and round-trip verify."""
    decoded = decompress_zstd(raw_zstd)
    res = patch_seed_proto(decoded, country=country, add_missing=add_missing)
    if not res.changed:
        return raw_zstd, res
    recompressed = compress_zstd(res.patched_proto)
    if decompress_zstd(recompressed) != res.patched_proto:
        raise SeedFormatError("Zstandard round-trip verification failed")
    return recompressed, res
