#!/usr/bin/env python3
"""AID-EMIT-1 conformance validator — "is this a well-formed AID-EMIT-1 record?"

The standalone validator named in ``docs/specs/aid-emit-1.md`` §12. Checks
NDJSON record files against the spec with **nothing but the Python standard
library** — no keys fetched, no packages installed, no network. ECDSA P-256
signature verification is implemented in pure Python so the validator stays
portable (slow but correct; this is a validator, not an ingest path).

What it checks, by spec section:

- **§3/§6 well-formedness** — `metadata.uid` on every chained record;
  `record_integrity` declared in `metadata.profiles` when chaining is on;
  exactly one `attestation_list` entry carrying `uid` / `chain_uid` /
  `fingerprint` (64 lowercase hex, SHA-256/Hex enums, serialization 2 or 99);
  `authority_uid` present whenever the record is signed; `prev_event` with
  `uid` + `fingerprint` (+ `type_uid`, recommended).
- **§4/§11 fingerprint** — reconstructs the covered bytes (strip
  `attestation_list[0].fingerprint` / `.signatures`, strip
  `unmapped.signature_b64` / `signature_key_id`, drop `unmapped` if emptied;
  canonicalize per RFC 8785: keys in UTF-16 code-unit order, floats in the
  ES6 form, integers as their exact digits) and recomputes SHA-256. Since
  1.2.0 the §4 value space is the whole of RFC 8785, so no key or number
  is rejected; a non-finite number, which JSON cannot carry, is
  `E-JCS-NUMBER`.
- **§5/§11 signature** — with ``--key``, verifies the DER ECDSA-P256
  signature over the DSSE PAE of the same covered bytes, and checks the
  `digital_signature` descriptor enums (algorithm 3 = ECDSA,
  serialization 5 = DSSE). The signature is read from OCSF 1.10's
  `attestation_list[0].signatures[0].value` when that key is present,
  else from `unmapped.signature_b64`; both present with different values
  is warned as `W-SIG-BOTH`. Both locations are outside the covered bytes.
- **5.1/11 post-quantum seals (1.4.0)** - entries in
  `attestation_list[0].signatures[1..]` are checked for form (algorithm 99
  named in `algorithm`, DSSE, valid Base64 of the right length for the
  scheme, a `signatures[0]` beside them, no repeated scheme). With
  ``--pq-key ALGORITHM=PATH`` each seal is verified over the same DSSE
  PAE: SLH-DSA-SHA2-128s in pure Python (stdlib only, like the ECDSA
  check), ML-DSA-65/87 when the optional `cryptography` package provides
  ML-DSA (otherwise reported as `I-PQ-SKIP`, never as a failure). The run of
  records after each chain's last verified seal is reported as
  `I-PQ-COVER`; ``--max-unsealed N`` turns a longer run into `E-PQ-COVER`.
- **§6/§7/§11.4 chain** — per `chain_uid`: genesis omits `prev_event`;
  each successor's `prev_event.uid` / `.fingerprint.value` match the
  predecessor's `metadata.uid` / recomputed fingerprint; duplicate
  `metadata.uid` is reported as an idempotent-replay finding; `stream_seq`
  must be dense per `(epoch, stream_id)` and start at 0 (a higher first
  value is warned as `W-STREAM-HEAD`) — a gap is **surfaced as a
  finding, never repaired** (warning by default, error with
  ``--strict-gaps``); a decrease is an ordering error. Stream stamps are
  read from `unmapped."aid.stream"`, else from the retired pre-1.2.0 name
  `unmapped."cpex.stream"` (warned as `W-VOCAB-RETIRED`, §1.1); a record
  carrying both is warned as `W-STREAM-VOCAB`.

Non-6003 records (e.g. proposed-class drafts using the same
`record_integrity` carrier) get the integrity/chain checks with the
AID-EMIT-1 class-level checks skipped and noted.

Requires Python 3.10+ (for `zip(..., strict=True)`, which the repo's ruff
config mandates via B905). Stdlib-only otherwise — no pip install, which
is the point: a verifier should not have to trust our dependency tree to
check our records.

Usage:
    python3 aid_emit1_validator.py FILE [FILE ...] [--key PUBKEY.pem]
                                   [--pq-key ALGORITHM=PATH ...]
                                   [--max-unsealed N]
                                   [--strict-gaps] [--json]
    python3 aid_emit1_validator.py - < records.ndjson

Exit codes: 0 conformant (warnings allowed) · 1 conformance failures ·
2 usage/input error.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import decimal
import hashlib
import hmac
import json
import math
import re
import sys

if sys.version_info < (3, 10):  # noqa: UP036 — the check is the point
    sys.exit(
        f"aid_emit1_validator requires Python 3.10+ (found "
        f"{sys.version_info.major}.{sys.version_info.minor}). "
        "Reported by an outside verifier on 2026-08-31, who hit the "
        "failure as an opaque TypeError deep in a chain check."
    )

from dataclasses import dataclass, field  # noqa: E402 — after the version gate

SPEC = "AID-EMIT-1 v1.4.0-draft (docs/specs/aid-emit-1.md)"
DSSE_PAYLOAD_TYPE = b"application/vnd.ocsf.event+json"
HEX64 = re.compile(r"^[0-9a-f]{64}$")

# Where a record's stream stamps live, in lookup order: "aid.stream" is the
# 1.2.0 name; "cpex.stream" is the retired pre-1.2.0 name, accepted for
# records from pre-release builds (spec section 1.1). Same structure, one key.
STREAM_STAMP_KEYS = ("aid.stream", "cpex.stream")

# ---------------------------------------------------------------------------
# Canonicalization (§4)
# ---------------------------------------------------------------------------


def _es6_number(f: float) -> str:
    """ES6 Number::toString, the float form RFC 8785 section 3.2.2.3 mandates.

    ``repr`` gives the shortest round-trip digits with ties to even, which is
    the digit choice ES6 makes; the rest is the placement rule on the digit
    count ``k`` and the decimal point position ``n``.
    """
    if not math.isfinite(f):
        raise ValueError(f"non-finite number {f!r} has no JSON form")
    if f == 0:
        return "0"
    sign = "-" if f < 0 else ""
    digits_tuple, exponent = decimal.Decimal(repr(abs(f))).as_tuple()[1:]
    digits = "".join(map(str, digits_tuple)).rstrip("0") or "0"
    n = len(digits_tuple) + exponent
    k = len(digits)
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    mantissa = digits[0] + ("." + digits[1:] if k > 1 else "")
    return f"{sign}{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"


def _jcs(node, out: list) -> None:
    """Append the RFC 8785 serialization of ``node`` to ``out``."""
    if isinstance(node, dict):
        out.append("{")
        first = True
        # Section 3.2.3: property names sort as UTF-16 code unit sequences.
        for k in sorted(node, key=lambda key: key.encode("utf-16-be")):
            if not first:
                out.append(",")
            first = False
            out.append(json.dumps(k, ensure_ascii=False))
            out.append(":")
            _jcs(node[k], out)
        out.append("}")
    elif isinstance(node, list):
        out.append("[")
        for i, v in enumerate(node):
            if i:
                out.append(",")
            _jcs(v, out)
        out.append("]")
    elif isinstance(node, bool):
        out.append("true" if node else "false")
    elif node is None:
        out.append("null")
    elif isinstance(node, int):
        # Exact digits: the stream epoch exceeds 2**53 (spec section 4).
        out.append(str(node))
    elif isinstance(node, float):
        out.append(_es6_number(node))
    else:
        # Strings: json.dumps escapes exactly as section 3.2.2.2 requires.
        out.append(json.dumps(node, ensure_ascii=False))


def canonical_bytes(obj) -> bytes:
    """RFC 8785 (JCS) canonical form of ``obj``, for the whole value space.

    Raises ``ValueError`` for a non-finite number, which JSON cannot carry.
    """
    out: list = []
    _jcs(obj, out)
    return "".join(out).encode("utf-8")


def covered_bytes(event: dict) -> bytes:
    """§4: the bytes the fingerprint and signature cover, from an emitted record."""
    ev = copy.deepcopy(event)
    atts = ev.get("attestation_list")
    if isinstance(atts, list) and atts and isinstance(atts[0], dict):
        atts[0].pop("fingerprint", None)
        atts[0].pop("signatures", None)
    un = ev.get("unmapped")
    if isinstance(un, dict):
        un.pop("signature_b64", None)
        un.pop("signature_key_id", None)
        if not un:
            ev.pop("unmapped", None)
    return canonical_bytes(ev)


SIG_VALUE_PATH = "attestation_list[0].signatures[0].value"
SIG_LEGACY_PATH = "unmapped.signature_b64"


def signature_location(ev: dict) -> tuple[object, str | None, bool]:
    """Find the base64 DER signature: ``(value, path, conflict)``.

    OCSF 1.10.0 added ``digital_signature.value`` (ocsf-schema #1709), where
    AID-EMIT-1 1.3.0 records carry the signature; pre-1.3.0 records carry it
    in ``unmapped.signature_b64`` (§11 step 3). If the 1.10 key is present it is the
    signature, whatever it holds: a malformed ``value`` is an error, never a
    reason to fall back to the old field. ``conflict`` is True when both are
    present and differ. ``path`` is None for an unsigned record.
    """
    un = ev.get("unmapped")
    legacy = un.get("signature_b64") if isinstance(un, dict) else None
    atts = ev.get("attestation_list")
    att = atts[0] if isinstance(atts, list) and atts else None
    sigs = att.get("signatures") if isinstance(att, dict) else None
    first = sigs[0] if isinstance(sigs, list) and sigs else None
    if isinstance(first, dict) and "value" in first:
        value = first["value"]
        return value, SIG_VALUE_PATH, legacy is not None and legacy != value
    if legacy is not None:
        return legacy, SIG_LEGACY_PATH, False
    return None, None, False


def dsse_pae(payload: bytes) -> bytes:
    """§5: DSSE Pre-Authentication Encoding over the covered bytes."""
    t = DSSE_PAYLOAD_TYPE
    return b"DSSEv1 %d %s %d %s" % (len(t), t, len(payload), payload)


# ---------------------------------------------------------------------------
# Pure-Python ECDSA P-256 verification (§5) — stdlib only, by design.
# ---------------------------------------------------------------------------

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5

_INF = None  # point at infinity


def _on_curve(pt) -> bool:
    if pt is _INF:
        return True
    x, y = pt
    return (y * y - (x * x * x + A * x + B)) % P == 0


def _pt_add(p1, p2):
    if p1 is _INF:
        return p2
    if p2 is _INF:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % P == 0:
        return _INF
    if p1 == p2:
        lam = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    y3 = (lam * (x1 - x3) - y1) % P
    return (x3, y3)


def _pt_mul(k: int, pt):
    acc = _INF
    addend = pt
    while k:
        if k & 1:
            acc = _pt_add(acc, addend)
        addend = _pt_add(addend, addend)
        k >>= 1
    return acc


# --- minimal DER (TLV) parsing: just enough for SPKI and ECDSA-Sig ---------


def _der_read(data: bytes, off: int):
    """Return (tag, value, next_offset). Raises ValueError on malformed DER."""
    if off + 2 > len(data):
        raise ValueError("truncated DER")
    tag = data[off]
    length = data[off + 1]
    off += 2
    if length & 0x80:
        nbytes = length & 0x7F
        if nbytes == 0 or off + nbytes > len(data):
            raise ValueError("bad DER length")
        length = int.from_bytes(data[off : off + nbytes], "big")
        off += nbytes
    if off + length > len(data):
        raise ValueError("truncated DER value")
    return tag, data[off : off + length], off + length


_OID_EC_PUBLIC_KEY = bytes.fromhex("2a8648ce3d0201")  # 1.2.840.10045.2.1
_OID_PRIME256V1 = bytes.fromhex("2a8648ce3d030107")  # 1.2.840.10045.3.1.7


def load_p256_public_key(pem: str):
    """Parse a PEM SubjectPublicKeyInfo into an affine P-256 point."""
    m = re.search(r"-----BEGIN PUBLIC KEY-----(.*?)-----END PUBLIC KEY-----", pem, re.S)
    if not m:
        raise ValueError("not a PEM SubjectPublicKeyInfo (-----BEGIN PUBLIC KEY-----)")
    der = base64.b64decode("".join(m.group(1).split()))
    tag, spki, _ = _der_read(der, 0)
    if tag != 0x30:
        raise ValueError("SPKI: expected outer SEQUENCE")
    tag, alg, off = _der_read(spki, 0)
    if tag != 0x30:
        raise ValueError("SPKI: expected AlgorithmIdentifier SEQUENCE")
    t1, oid1, aoff = _der_read(alg, 0)
    t2, oid2, _ = _der_read(alg, aoff)
    if t1 != 0x06 or oid1 != _OID_EC_PUBLIC_KEY:
        raise ValueError("SPKI: not an EC public key")
    if t2 != 0x06 or oid2 != _OID_PRIME256V1:
        raise ValueError("SPKI: curve is not prime256v1 (P-256)")
    tag, bits, _ = _der_read(spki, off)
    if tag != 0x03 or len(bits) != 1 + 65 or bits[0] != 0 or bits[1] != 0x04:
        raise ValueError("SPKI: expected uncompressed P-256 point")
    x = int.from_bytes(bits[2:34], "big")
    y = int.from_bytes(bits[34:66], "big")
    pt = (x, y)
    if not _on_curve(pt):
        raise ValueError("public key point is not on P-256")
    return pt


def parse_der_signature(sig: bytes) -> tuple[int, int]:
    tag, seq, _ = _der_read(sig, 0)
    if tag != 0x30:
        raise ValueError("signature: expected DER SEQUENCE")
    t1, rb, off = _der_read(seq, 0)
    t2, sb, _ = _der_read(seq, off)
    if t1 != 0x02 or t2 != 0x02:
        raise ValueError("signature: expected two DER INTEGERs")
    return int.from_bytes(rb, "big"), int.from_bytes(sb, "big")


def ecdsa_p256_sha256_verify(pubkey, message: bytes, der_signature: bytes) -> bool:
    try:
        r, s = parse_der_signature(der_signature)
    except ValueError:
        return False
    if not (1 <= r < N and 1 <= s < N):
        return False
    e = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, N)
    u1 = (e * w) % N
    u2 = (r * w) % N
    pt = _pt_add(_pt_mul(u1, (GX, GY)), _pt_mul(u2, pubkey))
    if pt is _INF:
        return False
    return pt[0] % N == r


# ---------------------------------------------------------------------------
# Pure-Python SLH-DSA-SHA2-128s verification (5.1, FIPS 205), stdlib only.
# Verify-only subset of the FIPS 205 algorithms, numbered as in FIPS 205
# (August 2024). Interoperates with liboqs SLH_DSA_PURE_SHA2_128S; the
# platform test suite checks it against a committed liboqs vector. Names are
# prefixed (_SLH_, _slh_, _Slh) so they cannot collide with the P-256 constants above.
# ---------------------------------------------------------------------------

_SLH_N = 16  # security parameter (bytes)
_SLH_H = 63  # total tree height
_SLH_D = 7  # hypertree layers
_SLH_HP = 9  # height of each XMSS tree (h')
_SLH_A = 12  # FORS tree height
_SLH_K = 14  # FORS trees
_SLH_LG_W = 4
_SLH_W = 16
_SLH_M = 30  # message digest length (bytes)
_SLH_LEN1 = 32
_SLH_LEN2 = 3
_SLH_LEN = _SLH_LEN1 + _SLH_LEN2

_SLH_PUBLIC_KEY_BYTES = 2 * _SLH_N
_SLH_SIGNATURE_BYTES = (1 + _SLH_K * (1 + _SLH_A) + _SLH_H + _SLH_D * _SLH_LEN) * _SLH_N  # 7856

# Address types (FIPS 205 section 4.2)
_SLH_WOTS_HASH = 0
_SLH_WOTS_PK = 1
_SLH_TREE = 2
_SLH_FORS_TREE = 3
_SLH_FORS_ROOTS = 4

_SLH_MD_BYTES = (_SLH_K * _SLH_A + 7) // 8  # 21
_SLH_TREE_BYTES = (_SLH_H - _SLH_H // _SLH_D + 7) // 8  # 7
_SLH_LEAF_BYTES = (_SLH_H // _SLH_D + 7) // 8  # 2


class _SlhAdrs:
    """The 32-byte hash address (FIPS 205 section 4.2)."""

    __slots__ = ("b",)

    def __init__(self, raw: bytes | bytearray | None = None) -> None:
        self.b = bytearray(raw) if raw is not None else bytearray(32)

    def copy(self) -> _SlhAdrs:
        return _SlhAdrs(self.b)

    def set_layer(self, v: int) -> None:
        self.b[0:4] = v.to_bytes(4, "big")

    def set_tree(self, v: int) -> None:
        self.b[4:16] = v.to_bytes(12, "big")

    def set_type_and_clear(self, v: int) -> None:
        self.b[16:20] = v.to_bytes(4, "big")
        self.b[20:32] = bytes(12)

    def set_keypair(self, v: int) -> None:
        self.b[20:24] = v.to_bytes(4, "big")

    def get_keypair(self) -> int:
        return int.from_bytes(self.b[20:24], "big")

    def set_chain(self, v: int) -> None:
        self.b[24:28] = v.to_bytes(4, "big")

    def set_tree_height(self, v: int) -> None:
        self.b[24:28] = v.to_bytes(4, "big")

    def set_hash(self, v: int) -> None:
        self.b[28:32] = v.to_bytes(4, "big")

    def set_tree_index(self, v: int) -> None:
        self.b[28:32] = v.to_bytes(4, "big")

    def get_tree_index(self) -> int:
        return int.from_bytes(self.b[28:32], "big")

    def compressed(self) -> bytes:
        """ADRSc, the 22-byte form the SHA2 instantiations hash (section 11.2)."""
        b = self.b
        return bytes(b[3:4]) + bytes(b[8:16]) + bytes(b[19:20]) + bytes(b[20:32])


class _SlhCtx:
    """Per-key hash context. SHA-256 of PK.seed padded to one block is the
    same for every F, H and T_l call, so it is computed once and copied
    (the optimization FIPS 205 section 11.2 notes)."""

    __slots__ = ("pk_seed", "_base")

    def __init__(self, pk_seed: bytes) -> None:
        self.pk_seed = pk_seed
        self._base = hashlib.sha256(pk_seed + bytes(64 - _SLH_N))

    def _h(self, adrs: _SlhAdrs, data: bytes) -> bytes:
        h = self._base.copy()
        h.update(adrs.compressed())
        h.update(data)
        return h.digest()[:_SLH_N]

    # F, H and T_l are all Trunc_n(SHA-256(PK.seed || pad || ADRSc || M)) at n=16.
    f = _h
    h = _h
    t = _h


def _slh_mgf1_sha256(seed: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return bytes(out[:length])


def _slh_h_msg(r: bytes, pk_seed: bytes, pk_root: bytes, msg: bytes) -> bytes:
    inner = hashlib.sha256(r + pk_seed + pk_root + msg).digest()
    return _slh_mgf1_sha256(r + pk_seed + inner, _SLH_M)


def _slh_base_2b(x: bytes, b: int, out_len: int) -> list[int]:
    """Algorithm 4."""
    i = bits = total = 0
    out = []
    mask = (1 << b) - 1
    for _ in range(out_len):
        while bits < b:
            total = (total << 8) | x[i]
            i += 1
            bits += 8
        bits -= b
        out.append((total >> bits) & mask)
    return out


def _slh_chain(ctx: _SlhCtx, x: bytes, i: int, s: int, adrs: _SlhAdrs) -> bytes:
    """Algorithm 5."""
    for j in range(i, i + s):
        adrs.set_hash(j)
        x = ctx.f(adrs, x)
    return x


def _slh_wots_digits(msg: bytes) -> list[int]:
    digits = _slh_base_2b(msg, _SLH_LG_W, _SLH_LEN1)
    csum = sum(_SLH_W - 1 - d for d in digits)
    csum <<= (8 - ((_SLH_LEN2 * _SLH_LG_W) % 8)) % 8
    digits += _slh_base_2b(
        csum.to_bytes((_SLH_LEN2 * _SLH_LG_W + 7) // 8, "big"), _SLH_LG_W, _SLH_LEN2
    )
    return digits


def _slh_wots_pk_from_chains(ctx: _SlhCtx, tops: list[bytes], adrs: _SlhAdrs) -> bytes:
    pk_adrs = adrs.copy()
    pk_adrs.set_type_and_clear(_SLH_WOTS_PK)
    pk_adrs.set_keypair(adrs.get_keypair())
    return ctx.t(pk_adrs, b"".join(tops))


def _slh_wots_pk_from_sig(ctx: _SlhCtx, sig: bytes, msg: bytes, adrs: _SlhAdrs) -> bytes:
    """Algorithm 8."""
    digits = _slh_wots_digits(msg)
    tops = []
    for i in range(_SLH_LEN):
        adrs.set_chain(i)
        tops.append(
            _slh_chain(
                ctx, sig[i * _SLH_N : (i + 1) * _SLH_N], digits[i], _SLH_W - 1 - digits[i], adrs
            )
        )
    return _slh_wots_pk_from_chains(ctx, tops, adrs)


def _slh_xmss_pk_from_sig(ctx: _SlhCtx, idx: int, sig: bytes, msg: bytes, adrs: _SlhAdrs) -> bytes:
    """Algorithm 11."""
    adrs.set_type_and_clear(_SLH_WOTS_HASH)
    adrs.set_keypair(idx)
    node = _slh_wots_pk_from_sig(ctx, sig[: _SLH_LEN * _SLH_N], msg, adrs)
    auth = sig[_SLH_LEN * _SLH_N :]
    adrs.set_type_and_clear(_SLH_TREE)
    adrs.set_tree_index(idx)
    for k in range(_SLH_HP):
        adrs.set_tree_height(k + 1)
        a_k = auth[k * _SLH_N : (k + 1) * _SLH_N]
        if (idx >> k) & 1 == 0:
            adrs.set_tree_index(adrs.get_tree_index() // 2)
            node = ctx.h(adrs, node + a_k)
        else:
            adrs.set_tree_index((adrs.get_tree_index() - 1) // 2)
            node = ctx.h(adrs, a_k + node)
    return node


def _slh_ht_verify(
    ctx: _SlhCtx, msg: bytes, sig_ht: bytes, idx_tree: int, idx_leaf: int, pk_root: bytes
) -> bool:
    """Algorithm 13."""
    step = (_SLH_HP + _SLH_LEN) * _SLH_N
    adrs = _SlhAdrs()
    adrs.set_tree(idx_tree)
    node = _slh_xmss_pk_from_sig(ctx, idx_leaf, sig_ht[:step], msg, adrs)
    for j in range(1, _SLH_D):
        idx_leaf = idx_tree % (1 << _SLH_HP)
        idx_tree >>= _SLH_HP
        adrs.set_layer(j)
        adrs.set_tree(idx_tree)
        node = _slh_xmss_pk_from_sig(ctx, idx_leaf, sig_ht[j * step : (j + 1) * step], node, adrs)
    return hmac.compare_digest(node, pk_root)


def _slh_fors_pk_from_sig(ctx: _SlhCtx, sig_fors: bytes, md: bytes, adrs: _SlhAdrs) -> bytes:
    """Algorithm 17."""
    roots = []
    for i, index in enumerate(_slh_base_2b(md, _SLH_A, _SLH_K)):
        base = i * (_SLH_A + 1) * _SLH_N
        adrs.set_tree_height(0)
        adrs.set_tree_index((i << _SLH_A) + index)
        node = ctx.f(adrs, sig_fors[base : base + _SLH_N])
        for j in range(_SLH_A):
            a_j = sig_fors[base + (j + 1) * _SLH_N : base + (j + 2) * _SLH_N]
            adrs.set_tree_height(j + 1)
            if (index >> j) & 1 == 0:
                adrs.set_tree_index(adrs.get_tree_index() // 2)
                node = ctx.h(adrs, node + a_j)
            else:
                adrs.set_tree_index((adrs.get_tree_index() - 1) // 2)
                node = ctx.h(adrs, a_j + node)
        roots.append(node)
    pk_adrs = adrs.copy()
    pk_adrs.set_type_and_clear(_SLH_FORS_ROOTS)
    pk_adrs.set_keypair(adrs.get_keypair())
    return ctx.t(pk_adrs, b"".join(roots))


def _slh_split_digest(digest: bytes) -> tuple[bytes, int, int]:
    md = digest[:_SLH_MD_BYTES]
    idx_tree = int.from_bytes(digest[_SLH_MD_BYTES : _SLH_MD_BYTES + _SLH_TREE_BYTES], "big")
    idx_tree %= 1 << (_SLH_H - _SLH_H // _SLH_D)
    off = _SLH_MD_BYTES + _SLH_TREE_BYTES
    idx_leaf = int.from_bytes(digest[off : off + _SLH_LEAF_BYTES], "big") % (
        1 << (_SLH_H // _SLH_D)
    )
    return md, idx_tree, idx_leaf


def _slh_fors_adrs(idx_tree: int, idx_leaf: int) -> _SlhAdrs:
    adrs = _SlhAdrs()
    adrs.set_tree(idx_tree)
    adrs.set_type_and_clear(_SLH_FORS_TREE)
    adrs.set_keypair(idx_leaf)
    return adrs


def slh_dsa_sha2_128s_verify(public_key: bytes, msg: bytes, signature: bytes) -> bool:
    """FIPS 205 Algorithms 24 and 20, pure mode, empty context. Never raises."""
    if len(public_key) != _SLH_PUBLIC_KEY_BYTES or len(signature) != _SLH_SIGNATURE_BYTES:
        return False
    pk_seed, pk_root = public_key[:_SLH_N], public_key[_SLH_N:]
    m = b"\x00\x00" + msg  # pure-mode prefix: domain 0, context length 0
    r = signature[:_SLH_N]
    fors_end = (1 + _SLH_K * (1 + _SLH_A)) * _SLH_N
    md, idx_tree, idx_leaf = _slh_split_digest(_slh_h_msg(r, pk_seed, pk_root, m))
    hctx = _SlhCtx(pk_seed)
    pk_fors = _slh_fors_pk_from_sig(
        hctx, signature[_SLH_N:fors_end], md, _slh_fors_adrs(idx_tree, idx_leaf)
    )
    return _slh_ht_verify(hctx, pk_fors, signature[fors_end:], idx_tree, idx_leaf, pk_root)


def mldsa_verify(algorithm: str, public_key: bytes, msg: bytes, signature: bytes):
    """ML-DSA via the optional `cryptography` package: True/False, or None when
    the package (or its ML-DSA support) is not installed. Pure mode, empty
    context, as section 5.1 fixes."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric import mldsa
    except ImportError:
        return None
    cls = {"ML-DSA-65": "MLDSA65PublicKey", "ML-DSA-87": "MLDSA87PublicKey"}[algorithm]
    key_cls = getattr(mldsa, cls, None)
    if key_cls is None:
        return None
    try:
        key_cls.from_public_bytes(public_key).verify(signature, msg)
    except (InvalidSignature, ValueError):
        return False
    return True


# Section 5.1: additional-signature schemes -> (signature bytes, public key bytes).
PQ_ALGORITHMS = {
    "ML-DSA-65": (3309, 1952),
    "ML-DSA-87": (4627, 2592),
    "SLH-DSA-SHA2-128s": (_SLH_SIGNATURE_BYTES, _SLH_PUBLIC_KEY_BYTES),
}


def pq_verify(algorithm: str, public_key: bytes, msg: bytes, signature: bytes):
    """True / False, or None when this environment cannot verify ``algorithm``."""
    if algorithm == "SLH-DSA-SHA2-128s":
        return slh_dsa_sha2_128s_verify(public_key, msg, signature)
    return mldsa_verify(algorithm, public_key, msg, signature)


def load_pq_public_key(algorithm: str, data: bytes) -> bytes:
    """A key file holds the raw public key bytes, or their standard Base64."""
    if algorithm not in PQ_ALGORITHMS:
        raise ValueError(
            f"unknown algorithm {algorithm!r}; expected one of {', '.join(PQ_ALGORITHMS)}"
        )
    want = PQ_ALGORITHMS[algorithm][1]
    if len(data) == want:
        return data
    try:
        raw = base64.b64decode(b"".join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != want:
        raise ValueError(f"{algorithm} public key must be {want} bytes (raw or Base64)")
    return raw


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass
class Findings:
    items: list = field(default_factory=list)
    pq_sealed: set = field(default_factory=set)  # record numbers with a verified seal

    def add(self, level: str, code: str, record: int | None, message: str) -> None:
        self.items.append({"level": level, "code": code, "record": record, "message": message})

    def error(self, code, record, message):
        self.add("ERROR", code, record, message)

    def warn(self, code, record, message):
        self.add("WARN", code, record, message)

    def info(self, code, record, message):
        self.add("INFO", code, record, message)

    @property
    def failed(self) -> bool:
        return any(f["level"] == "ERROR" for f in self.items)


# ---------------------------------------------------------------------------
# Record-level checks (§3, §4, §5, §6)
# ---------------------------------------------------------------------------


def check_record(ev: dict, idx: int, out: Findings, pubkey=None, pq_keys=None) -> str | None:
    """Validate one record; return its recomputed fingerprint (hex) or None."""
    atts = ev.get("attestation_list")
    chained = isinstance(atts, list) and len(atts) > 0

    metadata = ev.get("metadata")
    if not isinstance(metadata, dict):
        out.error("E-META", idx, "metadata object missing")
        metadata = {}

    if ev.get("class_uid") != 6003:
        out.warn(
            "W-CLASS",
            idx,
            f"class_uid {ev.get('class_uid')!r} is not API Activity (6003); "
            "AID-EMIT-1 class checks skipped, integrity checks still applied",
        )
    elif chained and "record_integrity" not in (metadata.get("profiles") or []):
        out.error(
            "E-PROFILE",
            idx,
            "chained record does not declare 'record_integrity' in metadata.profiles (§3)",
        )

    if not chained:
        out.warn(
            "W-UNCHAINED", idx, "no attestation_list: record is not chained; nothing to verify"
        )
        return None
    if len(atts) != 1:
        out.error(
            "E-ATT-COUNT", idx, f"expected exactly one attestation entry, found {len(atts)} (§6)"
        )
    att = atts[0] if isinstance(atts[0], dict) else {}

    if not metadata.get("uid"):
        out.error("E-UID", idx, "metadata.uid missing on a chained record (§6)")
    for req in ("uid", "chain_uid"):
        if not att.get(req):
            out.error("E-ATT-FIELD", idx, f"attestation_list[0].{req} missing (§6)")

    un = ev.get("unmapped") if isinstance(ev.get("unmapped"), dict) else {}
    sig_b64, sig_path, sig_conflict = signature_location(ev)
    signed = sig_path is not None
    if signed and not att.get("authority_uid"):
        out.error("E-AUTHORITY", idx, "signed record without attestation authority_uid (§6)")

    fp = att.get("fingerprint")
    sigs = att.get("signatures")
    if not fp and not sigs:
        out.error("E-AT-LEAST-ONE", idx, "attestation has neither fingerprint nor signatures")
        return None

    recomputed = None
    if isinstance(fp, dict):
        value = fp.get("value", "")
        if not HEX64.match(value or ""):
            out.error("E-FP-FORM", idx, "fingerprint.value is not 64 lowercase hex (§4)")
        if fp.get("algorithm_id") != 3:
            out.error(
                "E-FP-ALG",
                idx,
                f"fingerprint.algorithm_id {fp.get('algorithm_id')!r} != 3 (SHA-256)",
            )
        if fp.get("encoding_id") != 1:
            out.error(
                "E-FP-ENC", idx, f"fingerprint.encoding_id {fp.get('encoding_id')!r} != 1 (Hex)"
            )
        ser = fp.get("serialization_id")
        if ser not in (2, 99):
            out.error(
                "E-FP-SER",
                idx,
                f"fingerprint.serialization_id {ser!r} not in (2 JCS, 99 Other) (§4)",
            )
        elif ser == 99 and not fp.get("serialization"):
            out.warn(
                "W-FP-SER99", idx, "serialization_id 99 without a sibling naming the scheme (§4)"
            )

        try:
            recomputed = hashlib.sha256(covered_bytes(ev)).hexdigest()
        except ValueError as exc:
            out.error("E-JCS-NUMBER", idx, f"record cannot be canonicalized: {exc} (§4)")
            recomputed = None
        if value and HEX64.match(value) and recomputed is not None and recomputed != value:
            scheme = "JCS" if ser == 2 else f"scheme {fp.get('serialization')!r}"
            out.error(
                "E-FP-MISMATCH",
                idx,
                f"fingerprint does not reproduce under §4 covered bytes ({scheme}): "
                f"claimed {value[:16]}…, computed {recomputed[:16]}…",
            )

    if signed:
        descriptor = (sigs or [{}])[0] if isinstance(sigs, list) and sigs else {}
        if not descriptor:
            out.error(
                "E-SIG-DESC", idx, "signed record without a digital_signature descriptor (§5)"
            )
        else:
            if descriptor.get("algorithm_id") != 3:
                out.error("E-SIG-ALG", idx, "digital_signature.algorithm_id != 3 (ECDSA) (§5)")
            if descriptor.get("serialization_id") != 5:
                out.error("E-SIG-SER", idx, "digital_signature.serialization_id != 5 (DSSE) (§5)")
        if "signature_key_id" not in un:
            out.warn("W-SIG-KID", idx, "signature present without unmapped.signature_key_id (§5)")
        if sig_conflict:
            out.warn(
                "W-SIG-BOTH",
                idx,
                f"signature in both {SIG_VALUE_PATH} and {SIG_LEGACY_PATH} with different "
                f"values; read from {SIG_VALUE_PATH}",
            )
        if pubkey is not None:
            try:
                if not isinstance(sig_b64, str):
                    raise ValueError("not a string")
                der = base64.b64decode(sig_b64, validate=True)
            except (binascii.Error, ValueError):
                out.error("E-SIG-B64", idx, f"{sig_path} is not valid base64")
            else:
                if ecdsa_p256_sha256_verify(pubkey, dsse_pae(covered_bytes(ev)), der):
                    out.info(
                        "I-SIG-OK", idx, "DSSE ECDSA-P256 signature verifies over §4 covered bytes"
                    )
                else:
                    out.error(
                        "E-SIG-VERIFY",
                        idx,
                        "signature does not verify over the DSSE PAE of the covered bytes (§11)",
                    )
        else:
            out.info("I-SIG-SKIP", idx, "signature present; no --key given, verification skipped")

    if isinstance(sigs, list) and len(sigs) > 1:
        check_pq_seals(ev, idx, out, sigs, signed, pq_keys)

    return recomputed


def check_pq_seals(ev: dict, idx: int, out: Findings, sigs: list, signed: bool, pq_keys) -> None:
    """Section 5.1: additional signatures in ``signatures[1..]``."""
    if not signed:
        out.error(
            "E-PQ-PRIMARY", idx, "additional signatures without a signatures[0] signature (5.1)"
        )
    seen: set = set()
    message = None
    for pos, entry in enumerate(sigs[1:], start=1):
        where = f"signatures[{pos}]"
        if not isinstance(entry, dict) or "value" not in entry:
            out.error("E-PQ-DESC", idx, f"{where} is not a digital_signature with a value (5.1)")
            continue
        alg = entry.get("algorithm")
        if entry.get("algorithm_id") != 99:
            out.error("E-PQ-ALG", idx, f"{where}.algorithm_id != 99 (Other) (5.1)")
        if entry.get("serialization_id") != 5:
            out.error("E-PQ-SER", idx, f"{where}.serialization_id != 5 (DSSE) (5.1)")
        if alg in seen:
            out.error("E-PQ-DUP", idx, f"two additional signatures name {alg!r} (5.1)")
        seen.add(alg)
        if alg not in PQ_ALGORITHMS:
            out.info("I-PQ-UNKNOWN", idx, f"{where}: algorithm {alg!r} not implemented; ignored")
            continue
        try:
            if not isinstance(entry["value"], str):
                raise ValueError("not a string")
            sig = base64.b64decode(entry["value"], validate=True)
        except (binascii.Error, ValueError):
            out.error("E-PQ-B64", idx, f"{where}.value is not valid base64 (5.1)")
            continue
        if len(sig) != PQ_ALGORITHMS[alg][0]:
            out.error(
                "E-PQ-LEN",
                idx,
                f"{where}: {alg} signature is {len(sig)} bytes, expected "
                f"{PQ_ALGORITHMS[alg][0]} (5.1)",
            )
            continue
        keys = (pq_keys or {}).get(alg) or []
        if not keys:
            out.info("I-PQ-SKIP", idx, f"{where}: {alg} seal present; no --pq-key for it")
            continue
        if message is None:
            message = dsse_pae(covered_bytes(ev))
        results = [pq_verify(alg, key, message, sig) for key in keys]
        if any(r is True for r in results):
            out.pq_sealed.add(idx)
            out.info("I-PQ-OK", idx, f"{where}: {alg} seal verifies over the DSSE PAE (5.1)")
        elif all(r is None for r in results):
            out.info(
                "I-PQ-SKIP",
                idx,
                f"{where}: {alg} seal present; this Python cannot verify it "
                "(install the cryptography package with ML-DSA support)",
            )
        else:
            out.error(
                "E-PQ-VERIFY",
                idx,
                f"{where}: {alg} seal does not verify under any given key (11, step 5)",
            )


# ---------------------------------------------------------------------------
# Chain-level checks (§6, §7, §11 step 4)
# ---------------------------------------------------------------------------


def check_chains(
    events: list[dict], fingerprints: list[str | None], out: Findings, strict_gaps: bool
) -> None:
    heads: dict[str, tuple[str, str | None]] = {}  # chain_uid -> (last uid, last fp)
    seen_uids: dict[str, set] = {}
    streams: dict[
        tuple, list[tuple[int, int]]
    ] = {}  # (chain, epoch, stream_id) -> [(seq, record#)]

    for idx, (ev, fp) in enumerate(zip(events, fingerprints, strict=True), start=1):
        atts = ev.get("attestation_list")
        if not (isinstance(atts, list) and atts and isinstance(atts[0], dict)):
            continue
        att = atts[0]
        chain = att.get("chain_uid")
        uid = (ev.get("metadata") or {}).get("uid")
        if not chain:
            continue

        chain_seen = seen_uids.setdefault(chain, set())
        if uid and uid in chain_seen:
            out.warn(
                "W-DUP-UID",
                idx,
                f"duplicate metadata.uid {uid!r} in chain (idempotent replay?); not advancing chain",
            )
            continue
        if uid:
            chain_seen.add(uid)

        pe = att.get("prev_event")
        if chain not in heads:
            if pe is not None:
                out.warn(
                    "W-CHAIN-HEAD",
                    idx,
                    "first record of chain in input carries prev_event; chain head not in input, linkage unverifiable here",
                )
        elif pe is None:
            out.error("E-GENESIS", idx, "non-genesis record omits prev_event (§6)")
        else:
            prev_uid, prev_fp = heads[chain]
            if (
                not isinstance(pe, dict)
                or not pe.get("uid")
                or not isinstance(pe.get("fingerprint"), dict)
            ):
                out.error("E-PREV-FORM", idx, "prev_event missing uid or fingerprint object (§6)")
            else:
                if "type_uid" not in pe:
                    out.warn("W-PREV-TYPE", idx, "prev_event.type_uid missing (§6 lists it)")
                if pe["uid"] != prev_uid:
                    out.error(
                        "E-CHAIN-UID",
                        idx,
                        f"prev_event.uid {pe['uid']!r} != predecessor metadata.uid {prev_uid!r} (§11)",
                    )
                if prev_fp and pe["fingerprint"].get("value") != prev_fp:
                    out.error(
                        "E-CHAIN-FP",
                        idx,
                        "prev_event.fingerprint does not match predecessor's recomputed fingerprint (§11)",
                    )
        heads[chain] = (uid, fp)

        unmapped = ev.get("unmapped")
        unmapped = unmapped if isinstance(unmapped, dict) else {}
        stamp_keys = [k for k in STREAM_STAMP_KEYS if isinstance(unmapped.get(k), dict)]
        if len(stamp_keys) > 1:
            out.warn(
                "W-STREAM-VOCAB",
                idx,
                f"stream stamps in both {' and '.join(stamp_keys)}; read from {stamp_keys[0]}: "
                "a conforming emitter uses one vocabulary",
            )
        if stamp_keys and stamp_keys[0] == "cpex.stream":
            out.warn(
                "W-VOCAB-RETIRED",
                idx,
                "stream stamps under the retired cpex.stream name; "
                "1.2.0 emitters write aid.stream (§1.1)",
            )
        stream = unmapped[stamp_keys[0]] if stamp_keys else None
        if isinstance(stream, dict) and stream.get("stream_seq") is not None:
            key = (chain, stream.get("epoch"), stream.get("stream_id"))
            streams.setdefault(key, []).append((stream["stream_seq"], idx))

    for (_chain, epoch, stream_id), entries in streams.items():
        # §7: the first stream_seq of an (epoch, stream_id) is 0. An input
        # slice may legitimately start mid-epoch, so — like W-CHAIN-HEAD —
        # this is a warning that the head is not in the input, never an
        # error; the ingest path, which holds the whole history, records
        # it as an anomaly.
        head_seq, head_idx = entries[0]
        if head_seq != 0:
            out.warn(
                "W-STREAM-HEAD",
                head_idx,
                f"stream ({epoch}, {stream_id!r}) starts at stream_seq {head_seq}, not 0: "
                f"records 0..{head_seq - 1} not in input; head completeness unverifiable here (§7)",
            )
        prev_seq = None
        for seq, idx in entries:
            if prev_seq is not None:
                if seq <= prev_seq:
                    out.error(
                        "E-STREAM-ORDER",
                        idx,
                        f"stream_seq {seq} not increasing after {prev_seq} in ({epoch}, {stream_id!r}) (§7)",
                    )
                elif seq != prev_seq + 1:
                    level = out.error if strict_gaps else out.warn
                    level(
                        "GAP-STREAM",
                        idx,
                        f"stream_seq gap in ({epoch}, {stream_id!r}): expected {prev_seq + 1}, got {seq} — "
                        "a gap is evidence to surface, not repair (§7)",
                    )
            prev_seq = seq


def check_pq_coverage(events: list[dict], out: Findings, max_unsealed: int | None) -> None:
    """Section 11, step 5: report each chain's run after its last verified seal."""
    chains: dict[str, list[int]] = {}
    for idx, ev in enumerate(events, start=1):
        atts = ev.get("attestation_list")
        if isinstance(atts, list) and atts and isinstance(atts[0], dict):
            chain = atts[0].get("chain_uid")
            if chain:
                chains.setdefault(chain, []).append(idx)
    for chain, records in chains.items():
        sealed = [i for i in records if i in out.pq_sealed]
        run = len(records) - (records.index(sealed[-1]) + 1) if sealed else len(records)
        last = f"record {sealed[-1]}" if sealed else "none in input"
        msg = (
            f"chain {chain!r}: last verified post-quantum seal {last}; "
            f"{run} record(s) after it rest on ECDSA alone (5.1)"
        )
        if max_unsealed is not None and run > max_unsealed:
            out.error("E-PQ-COVER", records[-1], msg + f", over --max-unsealed {max_unsealed}")
        else:
            out.info("I-PQ-COVER", records[-1], msg)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def validate_stream(
    lines, out: Findings, pubkey=None, strict_gaps=False, pq_keys=None, max_unsealed=None
) -> int:
    events = []
    for lineno, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError as exc:
            out.error("E-JSON", lineno, f"line {lineno}: not valid JSON ({exc.msg})")
            continue
        if not isinstance(ev, dict):
            out.error("E-JSON", lineno, f"line {lineno}: not a JSON object")
            continue
        events.append(ev)

    fingerprints = [
        check_record(ev, i, out, pubkey, pq_keys) for i, ev in enumerate(events, start=1)
    ]
    check_chains(events, fingerprints, out, strict_gaps)
    if pq_keys or max_unsealed is not None:
        check_pq_coverage(events, out, max_unsealed)
    return len(events)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=f"Validate NDJSON records against {SPEC}.")
    parser.add_argument("files", nargs="+", help="NDJSON record files ('-' for stdin)")
    parser.add_argument(
        "--key", help="PEM P-256 public key for signature verification (§11 step 3)"
    )
    parser.add_argument(
        "--pq-key",
        action="append",
        default=[],
        metavar="ALGORITHM=PATH",
        help="post-quantum seal public key (raw bytes or Base64), repeatable (5.1); "
        f"ALGORITHM is one of {', '.join(PQ_ALGORITHMS)}",
    )
    parser.add_argument(
        "--max-unsealed",
        type=int,
        default=None,
        metavar="N",
        help="fail a chain whose last N+1 or more records carry no verified seal (11, step 5)",
    )
    parser.add_argument(
        "--strict-gaps", action="store_true", help="treat stream_seq gaps as errors (CI mode)"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable findings on stdout")
    args = parser.parse_args(argv)

    pubkey = None
    if args.key:
        try:
            with open(args.key, encoding="utf-8") as fh:
                pubkey = load_p256_public_key(fh.read())
        except (OSError, ValueError) as exc:
            print(f"error: cannot load public key: {exc}", file=sys.stderr)
            return 2

    pq_keys: dict[str, list[bytes]] = {}
    for spec in args.pq_key:
        alg, sep, path = spec.partition("=")
        if not sep or not path:
            print(f"error: --pq-key expects ALGORITHM=PATH, got {spec!r}", file=sys.stderr)
            return 2
        try:
            with open(path, "rb") as fh:
                pq_keys.setdefault(alg, []).append(load_pq_public_key(alg, fh.read()))
        except (OSError, ValueError) as exc:
            print(f"error: cannot load post-quantum key {spec!r}: {exc}", file=sys.stderr)
            return 2

    out = Findings()
    total = 0
    for path in args.files:
        try:
            if path == "-":
                total += validate_stream(
                    sys.stdin, out, pubkey, args.strict_gaps, pq_keys, args.max_unsealed
                )
            else:
                with open(path, encoding="utf-8") as fh:
                    total += validate_stream(
                        fh, out, pubkey, args.strict_gaps, pq_keys, args.max_unsealed
                    )
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if args.json:
        print(
            json.dumps(
                {"spec": SPEC, "records": total, "pass": not out.failed, "findings": out.items},
                indent=2,
            )
        )
    else:
        for f in out.items:
            where = f"record {f['record']}" if f["record"] else "input"
            print(f"{f['level']:5} {f['code']:15} {where}: {f['message']}")
        errors = sum(1 for f in out.items if f["level"] == "ERROR")
        warns = sum(1 for f in out.items if f["level"] == "WARN")
        verdict = "FAIL" if out.failed else "PASS"
        print(f"{verdict}: {total} records — {errors} errors, {warns} warnings ({SPEC})")

    return 1 if out.failed else 0


if __name__ == "__main__":
    sys.exit(main())
