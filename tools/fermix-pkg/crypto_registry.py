"""Crypto-agile inline signing envelope and hash/algorithm registries for Fermix (#209, #84).

Pure Python 3 standard library implementation (ADR-05 zero-dependency policy).
Specification: docs/specs/FMXLIB_AND_MANIFEST_RFC.md (Section 3).
"""

from __future__ import annotations

import hashlib
import re
import struct
from collections.abc import Collection, Sequence
from dataclasses import dataclass

# Inline signing envelope header (16 bytes, 8-byte aligned):
# alg_id: u16, sig_len: u16, hash_id: u8, flags: u8, reserved: u16, key_id: [u8; 8]
INLINE_ENVELOPE_HEADER_FMT = "<HHBBH8s"
INLINE_ENVELOPE_HEADER_SIZE = struct.calcsize(INLINE_ENVELOPE_HEADER_FMT)  # 16 bytes
KEY_ID_SIZE = 8
KEY_ID_HEX_RE = re.compile(r"^[0-9a-f]{16}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

# Inline Hash Registry (hash_id: u8)
HASH_ID_RESERVED = 0x00
HASH_ID_SHA256 = 0x01
HASH_ID_SM3 = 0x02
DEFAULT_HASH_ID = HASH_ID_SHA256

# Core Mandatory Signing Registry IDs (0x0001-0x00FF: PQ / Hybrid AND only, Ring 0 & Bridge eligible)
ALG_ID_RESERVED = 0x0000
ALG_ID_ML_DSA_65 = 0x0002
ALG_ID_ED25519_ML_DSA_65 = 0x0003
ALG_ID_SLH_DSA_SHA2_128S = 0x0004
ALG_ID_SM2_SM3_ML_DSA_65 = 0x0005
ALG_ID_SLH_DSA_SM3_128S = 0x0006
DEFAULT_CORE_ALG_ID = ALG_ID_ED25519_ML_DSA_65

# Legacy Classical Low-Privilege Interop Band (0x0100-0x01FF: Ring 3-B only; NEVER RING0_EXEC or BRIDGE_CTL)
ALG_ID_ECDSA_P256_RAW = 0x0101
ALG_ID_RSA_PSS_3072 = 0x0102
ALG_ID_SM2_SM3_RAW = 0x0103

# Normative SM2 Z_A preprocessing defaults (GB/T 32918.2 / GM/T 0009) for 0x0005 and 0x0103
SM2_DEFAULT_ID_A: bytes = b"1234567812345678"
SM2_DEFAULT_ENTL_A: int = 0x0080

CORE_RANGE_MIN = 0x0001
CORE_RANGE_MAX = 0x00FF
LEGACY_INTEROP_RANGE_MIN = 0x0100
LEGACY_INTEROP_RANGE_MAX = 0x01FF
FUTURE_STANDARD_RANGE_MIN = 0x0200
FUTURE_STANDARD_RANGE_MAX = 0x7FFF
ORG_PLUGIN_RANGE_MIN = 0x8000
ORG_PLUGIN_RANGE_MAX = 0xFFFF

# Privileged capabilities in Ceiling(ev) requiring Core Mandatory PQ/Hybrid endorsement
RING0_CAP = "RING0_EXEC"
BRIDGE_CAP = "BRIDGE_CTL"
KERNEL_PRIVILEGED_CAPS: frozenset[str] = frozenset({RING0_CAP, BRIDGE_CAP})

# Normalized excluded / banned algorithm names (standalone Ed25519/SM2, non-det ECDSA/ASN.1 DER, LMS/XMSS, Falcon)
EXCLUDED_CORE_ALGORITHMS: frozenset[str] = frozenset(
    {
        "p256",
        "ecdsa-p256",
        "ecdsa-p256-der",
        "ecdsa-asn1",
        "secp256r1",
        "ed25519",
        "rsa",
        "rsa-pss",
        "rsa-pkcs1v15",
        "ecdsa",
        "non-deterministic-ecdsa",
        "lms",
        "xmss",
        "lms/xmss",
        "fn-dsa",
        "falcon",
        "falcon-512",
        "falcon-1024",
        "sm2",
        "sm2(sm3)",
    }
)


class CryptoPolicyError(ValueError):
    """Raised when a hash/signature algorithm, envelope, or endorsement violates #209 policy."""


@dataclass(frozen=True)
class HashAlgorithm:
    """Metadata describing a registered inline hash algorithm (``hash_id: u8``)."""

    hash_id: int
    name: str
    display_name: str
    standard: str
    default: bool = False


@dataclass(frozen=True)
class SignatureAlgorithm:
    """Metadata describing a registered or explicitly permitted signature algorithm."""

    alg_id: int
    name: str
    display_name: str
    standard: str
    band: str  # "core" | "legacy_interop" | "future_standard" | "org_plugin"
    is_core: bool
    is_pq: bool
    ring0_eligible: bool
    bridge_eligible: bool
    ceiling_tier: str  # "ring0_and_bridge" | "ring3b_userspace"
    default_for_fmxlib: bool = False

    @property
    def kernel_eligible(self) -> bool:
        """True iff eligible for Ring 0 & Bridge endorsement (``RING0_EXEC`` / ``BRIDGE_CTL``)."""
        return self.ring0_eligible and self.bridge_eligible


@dataclass(frozen=True)
class InlineSignatureEnvelope:
    """Parsed crypto-agile inline signing envelope (16-byte header + sig_bytes)."""

    alg_id: int
    sig_len: int
    hash_id: int
    key_id: bytes
    sig_bytes: bytes

    @property
    def key_id_hex(self) -> str:
        """Return ``key_id`` as 16 lowercase hex characters."""
        return self.key_id.hex()


HASH_REGISTRY: dict[int, HashAlgorithm] = {
    HASH_ID_SHA256: HashAlgorithm(
        hash_id=HASH_ID_SHA256,
        name="sha-256",
        display_name="SHA-256",
        standard="NIST FIPS 180-4",
        default=True,
    ),
    HASH_ID_SM3: HashAlgorithm(
        hash_id=HASH_ID_SM3,
        name="sm3",
        display_name="SM3",
        standard="GB/T 32905 / ISO/IEC 10118-3",
        default=False,
    ),
}

_HASH_BY_NAME: dict[str, HashAlgorithm] = {
    "sha-256": HASH_REGISTRY[HASH_ID_SHA256],
    "sha256": HASH_REGISTRY[HASH_ID_SHA256],
    "sm3": HASH_REGISTRY[HASH_ID_SM3],
}

CORE_ALGORITHMS: dict[int, SignatureAlgorithm] = {
    ALG_ID_ML_DSA_65: SignatureAlgorithm(
        alg_id=ALG_ID_ML_DSA_65,
        name="ml-dsa-65",
        display_name="ML-DSA-65",
        standard="NIST FIPS 204",
        band="core",
        is_core=True,
        is_pq=True,
        ring0_eligible=True,
        bridge_eligible=True,
        ceiling_tier="ring0_and_bridge",
        default_for_fmxlib=False,
    ),
    ALG_ID_ED25519_ML_DSA_65: SignatureAlgorithm(
        alg_id=ALG_ID_ED25519_ML_DSA_65,
        name="ed25519+ml-dsa-65",
        display_name="Ed25519 + ML-DSA-65",
        standard="Ed25519 + NIST FIPS 204 (AND hybrid)",
        band="core",
        is_core=True,
        is_pq=True,
        ring0_eligible=True,
        bridge_eligible=True,
        ceiling_tier="ring0_and_bridge",
        default_for_fmxlib=True,
    ),
    ALG_ID_SLH_DSA_SHA2_128S: SignatureAlgorithm(
        alg_id=ALG_ID_SLH_DSA_SHA2_128S,
        name="slh-dsa-sha2-128s",
        display_name="SLH-DSA-SHA2-128s",
        standard="NIST FIPS 205",
        band="core",
        is_core=True,
        is_pq=True,
        ring0_eligible=True,
        bridge_eligible=True,
        ceiling_tier="ring0_and_bridge",
        default_for_fmxlib=False,
    ),
    ALG_ID_SM2_SM3_ML_DSA_65: SignatureAlgorithm(
        alg_id=ALG_ID_SM2_SM3_ML_DSA_65,
        name="sm2(sm3)+ml-dsa-65",
        display_name="SM2(SM3) + ML-DSA-65",
        standard="SM2(SM3) + NIST FIPS 204 (AND hybrid)",
        band="core",
        is_core=True,
        is_pq=True,
        ring0_eligible=True,
        bridge_eligible=True,
        ceiling_tier="ring0_and_bridge",
        default_for_fmxlib=False,
    ),
    ALG_ID_SLH_DSA_SM3_128S: SignatureAlgorithm(
        alg_id=ALG_ID_SLH_DSA_SM3_128S,
        name="slh-dsa-sm3-128s",
        display_name="SLH-DSA-SM3-128s",
        standard="SLH-DSA-SM3 (stateless SM3 PQ)",
        band="core",
        is_core=True,
        is_pq=True,
        ring0_eligible=True,
        bridge_eligible=True,
        ceiling_tier="ring0_and_bridge",
        default_for_fmxlib=False,
    ),
}

LEGACY_INTEROP_ALGORITHMS: dict[int, SignatureAlgorithm] = {
    ALG_ID_ECDSA_P256_RAW: SignatureAlgorithm(
        alg_id=ALG_ID_ECDSA_P256_RAW,
        name="ecdsa-p256-raw",
        display_name="ECDSA-P256-Raw",
        standard="RFC 6979 deterministic 64B raw r||s, no ASN.1 (Ring 3-B legacy interop only)",
        band="legacy_interop",
        is_core=False,
        is_pq=False,
        ring0_eligible=False,
        bridge_eligible=False,
        ceiling_tier="ring3b_userspace",
        default_for_fmxlib=False,
    ),
    ALG_ID_RSA_PSS_3072: SignatureAlgorithm(
        alg_id=ALG_ID_RSA_PSS_3072,
        name="rsa-pss-3072",
        display_name="RSA-PSS-3072",
        standard="RSA-PSS-3072 (Ring 3-B legacy enterprise PKI/HSM interop only)",
        band="legacy_interop",
        is_core=False,
        is_pq=False,
        ring0_eligible=False,
        bridge_eligible=False,
        ceiling_tier="ring3b_userspace",
        default_for_fmxlib=False,
    ),
    ALG_ID_SM2_SM3_RAW: SignatureAlgorithm(
        alg_id=ALG_ID_SM2_SM3_RAW,
        name="sm2-sm3-raw",
        display_name="SM2-SM3-Raw",
        standard="GB/T 32918 SM2 with SM3 raw 64B r||s, no ASN.1 (Ring 3-B legacy HSM/UKey interop only)",
        band="legacy_interop",
        is_core=False,
        is_pq=False,
        ring0_eligible=False,
        bridge_eligible=False,
        ceiling_tier="ring3b_userspace",
        default_for_fmxlib=False,
    ),
}

REGISTERED_ALGORITHMS: dict[int, SignatureAlgorithm] = {
    **CORE_ALGORITHMS,
    **LEGACY_INTEROP_ALGORITHMS,
}

_REGISTERED_BY_NAME: dict[str, SignatureAlgorithm] = {
    alg.name: alg for alg in REGISTERED_ALGORITHMS.values()
}
_REGISTERED_BY_NAME["sm2-sm3+ml-dsa-65"] = CORE_ALGORITHMS[ALG_ID_SM2_SM3_ML_DSA_65]


def _normalize_alg_name(name: str) -> str:
    compact = re.sub(r"\s*\+\s*", "+", name.strip().lower())
    return re.sub(r"\s+", "-", compact)


def lookup_hash_by_id(hash_id: int) -> HashAlgorithm:
    """Resolve ``hash_id: u8`` under fail-closed policy (``0x01`` SHA-256, ``0x02`` SM3)."""
    if not isinstance(hash_id, int) or isinstance(hash_id, bool) or not (0 <= hash_id <= 0xFF):
        raise CryptoPolicyError(f"hash_id must be an unsigned 8-bit integer, got {hash_id!r}")
    if hash_id in HASH_REGISTRY:
        return HASH_REGISTRY[hash_id]
    raise CryptoPolicyError(
        f"fail-closed: unknown or disallowed hash_id 0x{hash_id:02x}; no silent downgrade permitted"
    )


def lookup_hash_by_name(name: str) -> HashAlgorithm:
    """Resolve an inline hash algorithm name (``sha-256`` / ``sm3``) under fail-closed policy."""
    if not isinstance(name, str) or not name.strip():
        raise CryptoPolicyError(f"hash algorithm name must be a non-empty string, got {name!r}")
    normalized = _normalize_alg_name(name)
    if normalized in _HASH_BY_NAME:
        return _HASH_BY_NAME[normalized]
    raise CryptoPolicyError(
        f"fail-closed: unknown or disallowed hash algorithm {name!r}; no silent downgrade permitted"
    )


def resolve_hash_algorithm(
    *,
    hash_alg: str | None = None,
    hash_id: int | None = None,
) -> HashAlgorithm:
    """Resolve and cross-validate optional ``hash_alg`` and/or ``hash_id`` fields."""
    if hash_alg is None and hash_id is None:
        raise CryptoPolicyError("at least one of 'hash_alg' or 'hash_id' must be provided")
    by_name = lookup_hash_by_name(hash_alg) if hash_alg is not None else None
    by_id = lookup_hash_by_id(hash_id) if hash_id is not None else None
    if by_name is not None and by_id is not None and by_name.hash_id != by_id.hash_id:
        raise CryptoPolicyError(
            f"hash algorithm mismatch: hash_alg={hash_alg!r} (0x{by_name.hash_id:02x}) "
            f"does not match hash_id=0x{by_id.hash_id:02x} ({by_id.name!r})"
        )
    resolved = by_id if by_id is not None else by_name
    assert resolved is not None
    return resolved


def alg_id_range_kind(alg_id: int) -> str:
    """Classify a ``u16`` ``alg_id`` into its registry band."""
    if not isinstance(alg_id, int) or isinstance(alg_id, bool) or not (0 <= alg_id <= 0xFFFF):
        raise CryptoPolicyError(f"alg_id must be an unsigned 16-bit integer, got {alg_id!r}")
    if alg_id == ALG_ID_RESERVED:
        return "reserved"
    if CORE_RANGE_MIN <= alg_id <= CORE_RANGE_MAX:
        return "core"
    if LEGACY_INTEROP_RANGE_MIN <= alg_id <= LEGACY_INTEROP_RANGE_MAX:
        return "legacy_interop"
    if FUTURE_STANDARD_RANGE_MIN <= alg_id <= FUTURE_STANDARD_RANGE_MAX:
        return "future_standard"
    return "org_plugin"


def lookup_algorithm_by_id(
    alg_id: int,
    *,
    allowed_extension_ids: Collection[int] = (),
) -> SignatureAlgorithm:
    """Resolve ``alg_id`` under fail-closed policy.

    - ``0x0002-0x0006``: Core Mandatory PQ/Hybrid registry (Ring 0 & Bridge eligible).
    - ``0x0101-0x0103``: Legacy Classical Low-Privilege Interop (capped at Ring 3-B;
      NEVER eligible for ``RING0_EXEC`` or ``BRIDGE_CTL``).
    - ``0x0200-0xFFFF``: Future standards / org plugins; rejected unless explicitly
      present in ``allowed_extension_ids``, and NEVER eligible for ``RING0_EXEC`` or
      ``BRIDGE_CTL``.
    - All unknown, reserved, or unassigned IDs fail closed with ``CryptoPolicyError``.
    """
    kind = alg_id_range_kind(alg_id)
    if alg_id in REGISTERED_ALGORITHMS:
        return REGISTERED_ALGORITHMS[alg_id]
    if kind in ("future_standard", "org_plugin") and alg_id in allowed_extension_ids:
        return SignatureAlgorithm(
            alg_id=alg_id,
            name=f"ext-0x{alg_id:04x}",
            display_name=f"Extension 0x{alg_id:04x}",
            standard="future-standard" if kind == "future_standard" else "org-private-plugin",
            band=kind,
            is_core=False,
            is_pq=False,
            ring0_eligible=False,
            bridge_eligible=False,
            ceiling_tier="ring3b_userspace",
            default_for_fmxlib=False,
        )
    raise CryptoPolicyError(
        f"fail-closed: unknown or policy-disallowed alg_id 0x{alg_id:04x} ({kind}); "
        "no silent downgrade permitted"
    )


def lookup_algorithm_by_name(name: str) -> SignatureAlgorithm:
    """Resolve a registered signing algorithm name under fail-closed policy.

    Excluded / banned algorithms (standalone ``ed25519``, standalone ``sm2``,
    non-deterministic ``ecdsa`` / ASN.1 DER, ``lms``, ``xmss``, ``fn-dsa``,
    ``falcon``, ``rsa-pkcs1v15``) fail closed with ``CryptoPolicyError``.
    """
    if not isinstance(name, str) or not name.strip():
        raise CryptoPolicyError(f"signature algorithm name must be a non-empty string, got {name!r}")
    normalized = _normalize_alg_name(name)
    if normalized in EXCLUDED_CORE_ALGORITHMS:
        raise CryptoPolicyError(
            f"fail-closed: excluded/banned algorithm {name!r} is strictly rejected"
        )
    if normalized in _REGISTERED_BY_NAME:
        return _REGISTERED_BY_NAME[normalized]
    raise CryptoPolicyError(
        f"fail-closed: unknown or policy-disallowed signature algorithm {name!r}; "
        "no silent downgrade permitted"
    )


def resolve_algorithm(
    *,
    sig_alg: str | None = None,
    alg_id: int | None = None,
    allowed_extension_ids: Collection[int] = (),
) -> SignatureAlgorithm:
    """Resolve and cross-validate optional ``sig_alg`` and/or ``alg_id`` fields."""
    if sig_alg is None and alg_id is None:
        raise CryptoPolicyError("at least one of 'sig_alg' or 'alg_id' must be provided")
    by_name = lookup_algorithm_by_name(sig_alg) if sig_alg is not None else None
    by_id = (
        lookup_algorithm_by_id(alg_id, allowed_extension_ids=allowed_extension_ids)
        if alg_id is not None
        else None
    )
    if by_name is not None and by_id is not None and by_name.alg_id != by_id.alg_id:
        raise CryptoPolicyError(
            f"signature algorithm mismatch: sig_alg={sig_alg!r} (0x{by_name.alg_id:04x}) "
            f"does not match alg_id=0x{by_id.alg_id:04x} ({by_id.name!r})"
        )
    resolved = by_id if by_id is not None else by_name
    assert resolved is not None
    return resolved


def _resolve_specifier(
    alg: SignatureAlgorithm | int | str,
    *,
    allowed_extension_ids: Collection[int] = (),
) -> SignatureAlgorithm:
    if isinstance(alg, SignatureAlgorithm):
        return alg
    if isinstance(alg, int) and not isinstance(alg, bool):
        return lookup_algorithm_by_id(alg, allowed_extension_ids=allowed_extension_ids)
    if isinstance(alg, str):
        return lookup_algorithm_by_name(alg)
    raise CryptoPolicyError(f"unsupported algorithm specifier: {alg!r}")


def is_kernel_endorsement_eligible(
    alg: SignatureAlgorithm | int | str,
    *,
    allowed_extension_ids: Collection[int] = (),
) -> bool:
    """Return True iff ``alg`` is eligible for ``RING0_EXEC`` and ``BRIDGE_CTL`` endorsement.

    Only Core Mandatory PQ/Hybrid algorithms (``0x0002-0x0006``) return ``True``.
    Legacy classical interop (``0x0101``, ``0x0102``, ``0x0103``) and extension plugins return
    ``False``. Unknown or excluded algorithms fail closed.
    """
    resolved = _resolve_specifier(alg, allowed_extension_ids=allowed_extension_ids)
    return resolved.is_core and resolved.is_pq and resolved.ring0_eligible and resolved.bridge_eligible


def enforce_endorsement_policy(
    alg: SignatureAlgorithm | int | str,
    declared_caps: Sequence[str],
    *,
    allowed_extension_ids: Collection[int] = (),
) -> SignatureAlgorithm:
    """Validate that ``alg`` is permitted to endorse ``declared_caps`` in ``Ceiling(ev)``."""
    resolved = _resolve_specifier(alg, allowed_extension_ids=allowed_extension_ids)
    privileged = sorted(set(declared_caps) & KERNEL_PRIVILEGED_CAPS)
    if privileged and not (
        resolved.is_core and resolved.is_pq and resolved.ring0_eligible and resolved.bridge_eligible
    ):
        raise CryptoPolicyError(
            f"fail-closed: algorithm {resolved.name!r} (0x{resolved.alg_id:04x}, band={resolved.band}, "
            f"ceiling={resolved.ceiling_tier}) is strictly ineligible to endorse {privileged!r} in Ceiling(ev)"
        )
    return resolved


def validate_key_id_hex(key_id: str) -> bytes:
    """Validate a 16-char lowercase hex ``key_id`` string and return its 8 raw bytes."""
    if not isinstance(key_id, str) or not KEY_ID_HEX_RE.match(key_id):
        raise CryptoPolicyError(
            f"invalid key_id {key_id!r}: expected 16 lowercase hex chars (8 bytes)"
        )
    return bytes.fromhex(key_id)


def pack_inline_envelope(
    *,
    alg_id: int,
    key_id: bytes,
    sig_bytes: bytes,
    hash_id: int = DEFAULT_HASH_ID,
    allowed_extension_ids: Collection[int] = (),
) -> bytes:
    """Pack a validated crypto-agile inline signing envelope (``<HHBBH8s`` + ``sig_bytes``)."""
    lookup_algorithm_by_id(alg_id, allowed_extension_ids=allowed_extension_ids)
    lookup_hash_by_id(hash_id)
    if not isinstance(key_id, (bytes, bytearray)) or len(key_id) != KEY_ID_SIZE:
        raise CryptoPolicyError(f"key_id must be exactly {KEY_ID_SIZE} bytes")
    if not isinstance(sig_bytes, (bytes, bytearray)) or not (1 <= len(sig_bytes) <= 0xFFFF):
        raise CryptoPolicyError("sig_bytes must be non-empty and at most 65535 bytes")
    header = struct.pack(
        INLINE_ENVELOPE_HEADER_FMT,
        alg_id,
        len(sig_bytes),
        hash_id,
        0,
        0,
        bytes(key_id),
    )
    return header + bytes(sig_bytes)


def parse_inline_envelope(
    data: bytes,
    *,
    allowed_extension_ids: Collection[int] = (),
) -> InlineSignatureEnvelope:
    """Parse and fail-closed validate an inline signing envelope."""
    if len(data) < INLINE_ENVELOPE_HEADER_SIZE:
        raise CryptoPolicyError(
            f"inline signing envelope too short: {len(data)} bytes "
            f"(minimum {INLINE_ENVELOPE_HEADER_SIZE})"
        )
    alg_id, sig_len, hash_id, flags, reserved, key_id = struct.unpack_from(
        INLINE_ENVELOPE_HEADER_FMT, data, 0
    )
    if flags != 0 or reserved != 0:
        raise CryptoPolicyError(
            f"inline signing envelope has non-zero reserved/flags fields (flags=0x{flags:02x}, reserved=0x{reserved:04x})"
        )
    lookup_algorithm_by_id(alg_id, allowed_extension_ids=allowed_extension_ids)
    lookup_hash_by_id(hash_id)
    if sig_len == 0:
        raise CryptoPolicyError("inline signing envelope has zero-length signature")
    expected_len = INLINE_ENVELOPE_HEADER_SIZE + sig_len
    if len(data) != expected_len:
        raise CryptoPolicyError(
            f"inline signing envelope length mismatch: expected {expected_len} bytes, got {len(data)}"
        )
    return InlineSignatureEnvelope(
        alg_id=alg_id,
        sig_len=sig_len,
        hash_id=hash_id,
        key_id=key_id,
        sig_bytes=data[INLINE_ENVELOPE_HEADER_SIZE:],
    )


def compute_signing_transcript(
    *,
    payload_sha256: str,
    fmx1_abi_hash: str,
    has_untrusted_asm: bool,
    declared_caps: Sequence[str],
    hash_id: int = DEFAULT_HASH_ID,
) -> bytes:
    """Compute canonical signing transcript over the four #209 binding fields."""
    lookup_hash_by_id(hash_id)
    if not SHA256_HEX_RE.match(payload_sha256):
        raise CryptoPolicyError(f"invalid payload_sha256: {payload_sha256!r}")
    if not SHA256_HEX_RE.match(fmx1_abi_hash):
        raise CryptoPolicyError(f"invalid fmx1_abi_hash: {fmx1_abi_hash!r}")
    if not isinstance(has_untrusted_asm, bool):
        raise CryptoPolicyError("has_untrusted_asm must be a boolean")
    sorted_caps = sorted({str(c) for c in declared_caps})
    if any(not c.strip() for c in sorted_caps):
        raise CryptoPolicyError("declared_caps must not contain empty capability names")

    h = hashlib.sha256()
    h.update(b"FMXSIG1\x00")
    h.update(struct.pack("<B", hash_id))
    h.update(bytes.fromhex(payload_sha256))
    h.update(bytes.fromhex(fmx1_abi_hash))
    h.update(b"\x01" if has_untrusted_asm else b"\x00")
    h.update(struct.pack("<I", len(sorted_caps)))
    for cap in sorted_caps:
        cap_bytes = cap.encode("utf-8")
        h.update(struct.pack("<H", len(cap_bytes)))
        h.update(cap_bytes)
    return h.digest()
