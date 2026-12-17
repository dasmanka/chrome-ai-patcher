"""Tests for Zstandard StoredSeedInfo protobuf wire-level patching."""
from __future__ import annotations

import pytest

from chrome_ai_patcher.proto_seed import (
    SeedFormatError,
    compress_zstd,
    decompress_zstd,
    encode_string_field,
    encode_varint,
    iter_proto_fields,
    patch_seed_proto,
    patch_seed_zstd_bytes,
    summarize_seed_proto,
)


def _build_sample_seed(
    session: str | None = "cn",
    permanent: str | None = "cn",
    extra_unknown: bytes = b"",
) -> bytes:
    parts = [
        encode_string_field(1, "RAW_SEED_BINARY_PAYLOAD_" + "X" * 128),
        encode_string_field(2, "BASE64_SERVER_SIGNATURE=="),
        encode_varint((3 << 3) | 0) + encode_varint(159),
        encode_varint((4 << 3) | 0) + encode_varint(13441971341000000),
        encode_varint((5 << 3) | 0) + encode_varint(13441971392066956),
    ]
    if session is not None:
        parts.append(encode_string_field(6, session))
    if permanent is not None:
        parts.append(encode_string_field(7, permanent))
    parts.append(encode_string_field(8, "159.0.8154.59"))
    parts.append(encode_string_field(9, ""))
    if extra_unknown:
        parts.append(extra_unknown)
    return b"".join(parts)


def test_preserves_all_non_country_and_unknown_fields_byte_for_byte():
    # Include unknown varint (field 15), 64-bit fixed (field 16), 32-bit fixed (field 17), string (field 18)
    unknown = (
        encode_varint((15 << 3) | 0) + encode_varint(987654321)
        + encode_varint((16 << 3) | 1) + b"\x01\x02\x03\x04\x05\x06\x07\x08"
        + encode_varint((17 << 3) | 5) + b"\xaa\xbb\xcc\xdd"
        + encode_string_field(18, "future-chromium-field")
    )
    proto = _build_sample_seed(session="ru", permanent="de", extra_unknown=unknown)
    zraw = compress_zstd(proto)

    patched_z, res = patch_seed_zstd_bytes(zraw, country="us")
    assert res.changed is True
    assert res.before_session == "ru"
    assert res.before_permanent == "de"
    assert res.after_session == "us"
    assert res.after_permanent == "us"

    dec = decompress_zstd(patched_z)
    orig_non_country = [r.raw_bytes for r in iter_proto_fields(proto) if r.field_number not in (6, 7)]
    new_non_country = [r.raw_bytes for r in iter_proto_fields(dec) if r.field_number not in (6, 7)]
    assert new_non_country == orig_non_country

    summary = summarize_seed_proto(dec)
    assert summary["session_country_code"] == "us"
    assert summary["permanent_country_code"] == "us"
    assert summary["permanent_version"] == "159.0.8154.59"
    assert summary["unknown_fields"] == 4


def test_idempotent_second_run_returns_unchanged():
    zraw = compress_zstd(_build_sample_seed(session="us", permanent="us"))
    out, res = patch_seed_zstd_bytes(zraw, country="us")
    assert res.changed is False
    assert out == zraw


def test_missing_country_fields_opt_in_addition():
    proto = _build_sample_seed(session=None, permanent=None)
    res_skip = patch_seed_proto(proto, country="us", add_missing=False)
    assert res_skip.changed is False
    res_add = patch_seed_proto(proto, country="us", add_missing=True)
    assert res_add.changed is True
    assert res_add.added_fields == (6, 7)
    assert res_add.after_session == "us"
    assert res_add.after_permanent == "us"


def test_rejects_corrupt_zstd_and_invalid_country():
    with pytest.raises(SeedFormatError):
        patch_seed_zstd_bytes(b"not-a-valid-zstd-frame", country="us")
    with pytest.raises(SeedFormatError):
        patch_seed_proto(b"", country="us")
    with pytest.raises(ValueError):
        patch_seed_proto(_build_sample_seed(), country="usa")
