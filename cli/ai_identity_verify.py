#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Identity (jeff@ai-identity.co)
"""AI Identity — Offline Verification CLI.

Standalone tool for auditors to verify AI Identity forensic exports
completely offline — no database, no API, no network.

MIT licensed: run it, read it, fork it, embed it in your own audit
tooling. Verification must never require trusting the vendor — this
tool is the proof. (Full text: LICENSE in this directory, or
https://opensource.org/license/mit when this file ships alone inside
a Case File bundle.)

Five verification modes:
  report           - verify the HMAC chain-of-custody certificate on an exported report
  chain            - verify the full sequential HMAC audit chain from exported entries
  attestation      - verify an ECDSA-signed forensic attestation DSSE envelope
  inclusion-proof  - verify Merkle inclusion proofs against signed checkpoints
  bundle           - verify a whole Case File bundle, reporting each tier separately
                     (docs/forensics/export-bundle-format.md)

Requires: Python 3.9+ for `report` and `chain` (stdlib only). The
`attestation`, `inclusion-proof` and `bundle` commands additionally require the
`cryptography` package (`pip install cryptography`) for ECDSA verification.

HMAC key (report/chain): set AI_IDENTITY_HMAC_KEY environment variable.
Public key (attestation/inclusion-proof): provide via --pubkey <pem> or --jwks <file>.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

__version__ = "1.7.0"
TOOL_NAME = "ai-identity-verify"
GENESIS = "GENESIS"

# Key fingerprint — first 16 hex chars of SHA-256(key). Must match
# common/audit/writer.py:key_fingerprint. Exported entries carry the
# fingerprint of the HMAC key they were hashed under, so this tool can
# tell a key-epoch boundary apart from tampering.
KEY_FINGERPRINT_LEN = 16

# DSSE constants — must match common/schemas/forensic_attestation.py
ATTESTATION_PAYLOAD_TYPE = "application/vnd.ai-identity.attestation+json"
ATTESTATION_SCHEMA_VERSION = 1
DSSE_PREAMBLE = b"DSSEv1"

# ── Colour helpers ──────────────────────────────────────────────────────

_NO_COLOR = False


def _supports_color() -> bool:
    if _NO_COLOR:
        return False
    if os.environ.get("NO_COLOR"):
        return False
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def _green(text: str) -> str:
    return f"\033[32m{text}\033[0m" if _supports_color() else text


def _red(text: str) -> str:
    return f"\033[31m{text}\033[0m" if _supports_color() else text


def _bold(text: str) -> str:
    return f"\033[1m{text}\033[0m" if _supports_color() else text


def _dim(text: str) -> str:
    return f"\033[2m{text}\033[0m" if _supports_color() else text


# ── HMAC helpers (must match server exactly) ────────────────────────────


def _normalize_timestamp(ts: str) -> str:
    """Normalize ISO-8601 timestamps to match Python's datetime.isoformat().

    Converts trailing 'Z' to '+00:00' since the server uses
    datetime.isoformat() which always produces '+00:00'.
    """
    if ts.endswith("Z"):
        return ts[:-1] + "+00:00"
    return ts


def _get_hmac_key() -> bytes:
    """Read the HMAC key from the environment, returning raw bytes."""
    key = os.environ.get("AI_IDENTITY_HMAC_KEY")
    if not key:
        print(
            "Error: AI_IDENTITY_HMAC_KEY environment variable is not set.\n"
            "\n"
            "Set it to the same HMAC secret used by the AI Identity server:\n"
            "\n"
            "  export AI_IDENTITY_HMAC_KEY='your-hmac-secret-key'\n"
            "\n"
            "Then re-run this tool.",
            file=sys.stderr,
        )
        sys.exit(2)
    return key.encode("utf-8")


def _key_fingerprint(key: bytes) -> str:
    """SHA-256 hex of the key, truncated — matches the server's fingerprint."""
    return hashlib.sha256(key).hexdigest()[:KEY_FINGERPRINT_LEN]


def _get_hmac_keys(args: argparse.Namespace) -> list[bytes]:
    """All verification keys, primary (env) first, then any --key extras.

    An org's audit history can span key epochs (a regenerated key retires
    the old one; each epoch's rows verify only with that epoch's key).
    Supplying every key you hold lets one run cover every epoch.
    """
    keys = [_get_hmac_key()]
    for extra in getattr(args, "extra_keys", None) or []:
        key = extra.encode("utf-8")
        if key not in keys:
            keys.append(key)
    return keys


def _canonical_report_payload(
    report_id: str,
    generated_at: str,
    chain_valid: bool,
    total_entries: int,
    entries_verified: int,
) -> bytes:
    """Build the canonical JSON payload for report signature verification.

    Field order is determined by sort_keys=True; the dict literal order
    does not matter — json.dumps handles it.  This matches
    ``common.audit.writer.generate_report_signature`` exactly.
    """
    payload = {
        "entries_verified": entries_verified,
        "chain_valid": chain_valid,
        "generated_at": _normalize_timestamp(generated_at),
        "report_id": report_id,
        "total_entries": total_entries,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _compute_report_signature(
    key: bytes,
    report_id: str,
    generated_at: str,
    chain_valid: bool,
    total_entries: int,
    entries_verified: int,
) -> str:
    """Compute HMAC-SHA256 hex digest for a report certificate."""
    message = _canonical_report_payload(
        report_id,
        generated_at,
        chain_valid,
        total_entries,
        entries_verified,
    )
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _canonical_entry_payload(entry: dict[str, Any], prev_hash: str) -> bytes:
    """Build the canonical JSON payload for an audit chain entry.

    Mirrors ``common.audit.writer._canonical_payload`` exactly:
      - agent_id as string
      - cost_estimate_usd as string (or null)
      - created_at as ISO-8601 string
      - decision, endpoint, method as-is
      - latency_ms as int (or null)
      - prev_hash from chain (per-org chain uses prev_hash_org)
      - request_metadata as dict
    """
    cost = entry.get("cost_estimate_usd")
    payload = {
        "agent_id": str(entry["agent_id"]),
        "cost_estimate_usd": str(cost) if cost is not None else None,
        "created_at": _normalize_timestamp(entry["created_at"]),
        "decision": entry["decision"],
        "endpoint": entry["endpoint"],
        "latency_ms": entry.get("latency_ms"),
        "method": entry["method"],
        "prev_hash": prev_hash,
        "request_metadata": entry.get("request_metadata", {}),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _compute_entry_hash(key: bytes, entry: dict[str, Any], prev_hash: str) -> str:
    """Compute HMAC-SHA256 hex digest for an audit chain entry."""
    message = _canonical_entry_payload(entry, prev_hash)
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _entry_hash_matches_any(
    keys: list[bytes], entry: dict[str, Any], prev_hash: str, stored_hash: str
) -> tuple[bool, str]:
    """Recompute the entry hash with each key; return (matched, last recomputed).

    Entries without a recorded key fingerprint may belong to any epoch —
    accepting a match under ANY held key is safe because a match proves the
    content is exactly what that key signed.
    """
    recomputed = ""
    for key in keys:
        recomputed = _compute_entry_hash(key, entry, prev_hash)
        if hmac.compare_digest(recomputed, stored_hash):
            return True, recomputed
    return False, recomputed


def _print_wrong_key_hint(keys: list[bytes]) -> None:
    """Explain the 0-verified-from-entry-#1 pattern: key mismatch, not tampering."""
    fps = ", ".join(_key_fingerprint(k) for k in keys)
    print(
        "  Likely cause: KEY MISMATCH, not tampering. Every entry failed against\n"
        "                your key starting at the very first one, while the chain's\n"
        "                internal linkage is consistent — the classic signature of\n"
        "                verifying with the wrong key. Common reasons:\n"
        "                  - your organization's key was created AFTER these events\n"
        "                    (they were signed under an AI Identity platform key)\n"
        "                  - the key was regenerated since this export (use the\n"
        "                    retired key: Dashboard -> Organization -> Forensics)\n"
        "                  - a copy/paste error in the key\n"
        "                Pass additional keys with --key to cover earlier epochs.\n"
        f"                Fingerprint(s) of the key(s) you supplied: {fps}"
    )
    print()


def _entries_have_org_chain(entries: list[dict[str, Any]]) -> bool:
    """True if every entry carries the per-org chain fields.

    A forensics report exported after Phase 1 of the per-org chain
    migration carries ``prev_hash_org``/``entry_hash_org``/``org_chain_seq``
    on every event. Older reports won't have them — fall through to
    global-chain verify for those.
    """
    if not entries:
        return False
    for entry in entries:
        if entry.get("entry_hash_org") is None or entry.get("org_chain_seq") is None:
            return False
    return True


# ── File loading ────────────────────────────────────────────────────────


def _load_json(path: str) -> Any:
    """Load and parse a JSON file."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        print(f"Error: File not found: {path}", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as exc:
        print(f"Error: Invalid JSON in {path}: {exc}", file=sys.stderr)
        sys.exit(2)


# ── Report verification ────────────────────────────────────────────────


def _extract_report_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Extract the fields needed for report signature verification.

    Handles the standard ForensicsReportResponse JSON shape.
    """
    # Top-level fields
    report_id = data.get("report_id")
    generated_at = data.get("generated_at")
    signature = data.get("report_signature")

    if not all([report_id, generated_at, signature]):
        print(
            "Error: JSON file is missing required report fields "
            "(report_id, generated_at, report_signature).",
            file=sys.stderr,
        )
        sys.exit(2)

    # chain_verification may be nested or flat
    cv = data.get("chain_verification", data)
    chain_valid = cv.get("chain_valid", cv.get("valid"))
    total_entries = cv.get("total_entries")
    entries_verified = cv.get("entries_verified")

    if chain_valid is None or total_entries is None or entries_verified is None:
        print(
            "Error: JSON file is missing chain verification fields "
            "(chain_valid/valid, total_entries, entries_verified).",
            file=sys.stderr,
        )
        sys.exit(2)

    return {
        "report_id": report_id,
        "generated_at": generated_at,
        "chain_valid": chain_valid,
        "total_entries": total_entries,
        "entries_verified": entries_verified,
        "report_signature": signature,
    }


def _progress_bar(current: int, total: int, width: int = 32) -> str:
    """Render a simple progress bar string."""
    filled = width if total == 0 else int(width * current / total)
    bar = "\u2588" * filled + " " * (width - filled)
    return f"[{bar}] {current}/{total}"


def cmd_report(args: argparse.Namespace) -> int:
    """Verify a report's chain-of-custody certificate."""
    keys = _get_hmac_keys(args)
    data = _load_json(args.file)
    fields = _extract_report_fields(data)

    valid = False
    expected = ""
    for key in keys:
        expected = _compute_report_signature(
            key,
            report_id=fields["report_id"],
            generated_at=fields["generated_at"],
            chain_valid=fields["chain_valid"],
            total_entries=fields["total_entries"],
            entries_verified=fields["entries_verified"],
        )
        if hmac.compare_digest(expected, fields["report_signature"]):
            valid = True
            break

    # New exports state which key epoch signed the report; when the
    # signature fails and the fingerprints don't line up, the problem is
    # the key, not the report.
    report_fp = data.get("verification_key_fingerprint")
    held_fps = [_key_fingerprint(k) for k in keys]
    key_mismatch = bool(report_fp) and report_fp not in held_fps and not valid

    if args.json:
        result = {
            "tool": TOOL_NAME,
            "version": __version__,
            "command": "report",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": "valid" if valid else "invalid",
            "details": {
                "report_id": fields["report_id"],
                "generated_at": fields["generated_at"],
                "total_entries": fields["total_entries"],
                "entries_verified": fields["entries_verified"],
                "chain_valid": fields["chain_valid"],
                "signature_valid": valid,
            },
        }
        if key_mismatch:
            result["details"]["key_mismatch"] = {
                "report_key_fingerprint": report_fp,
                "supplied_key_fingerprints": held_fps,
            }
        print(json.dumps(result, indent=2))
    else:
        chain_mark = _green("\u2713") if fields["chain_valid"] else _red("\u2717")
        sig_text = _green("VALID \u2713") if valid else _red("INVALID \u2717")

        title = _bold("AI Identity \u2014 Report Verification")
        print(f"\n{title}")
        print("\u2550" * 34)
        print(f"  Report ID:    {fields['report_id']}")
        print(f"  Generated:    {fields['generated_at']}")
        print(
            f"  Entries:      {fields['total_entries']} total, "
            f"{fields['entries_verified']} verified"
        )
        print(f"  Chain Valid:  {chain_mark}")
        print()
        print(f"  Signature:    {sig_text}")
        if key_mismatch:
            print(
                "  Note:         KEY MISMATCH \u2014 this report was signed under key epoch\n"
                f"                {report_fp}, but your key(s) fingerprint to\n"
                f"                {', '.join(held_fps)}. Fetch the current key from\n"
                "                Dashboard -> Organization -> Forensics (or supply the\n"
                "                right retired key with --key) and re-run."
            )
        print()

        if args.verbose:
            print(_dim(f"  Expected:  {expected}"))
            print(_dim(f"  Got:       {fields['report_signature']}"))
            print()

    return 0 if valid else 1


# ── Chain verification ──────────────────────────────────────────────────


def _load_chain_entries(path: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Load audit chain entries (and the export's scope, when present).

    Accepts either:
      - A JSON array of entry objects  (bare export; no scope available)
      - A JSON object with an "events" key containing the array
        (ForensicsReportResponse shape; may carry a "scope" object)

    Returns (entries, scope). The scope matters for chain verification: an
    agent-scoped export is a sparse slice of the org's chain (other agents
    own the intervening sequence numbers), so gap/linkage rules differ.
    """
    data = _load_json(path)
    scope: dict[str, Any] | None = None

    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("events", data.get("entries", []))
        raw_scope = data.get("scope")
        if isinstance(raw_scope, dict):
            scope = raw_scope
        if not isinstance(entries, list):
            print(
                "Error: Could not find an array of audit entries in the JSON file.\n"
                "Expected a top-level array or an object with an 'events' key.",
                file=sys.stderr,
            )
            sys.exit(2)
    else:
        print("Error: Unexpected JSON structure.", file=sys.stderr)
        sys.exit(2)

    if len(entries) == 0:
        print("Warning: File contains zero audit entries.", file=sys.stderr)

    return entries, scope


def _cmd_chain_full(
    args: argparse.Namespace, keys: list[bytes], entries: list[dict[str, Any]], total: int
) -> int:
    """Verify the full HMAC audit chain (first entry has prev_hash=GENESIS)."""
    expected_prev_hash = GENESIS
    verified = 0
    break_info: dict[str, Any] | None = None

    for i, entry in enumerate(entries):
        stored_hash = entry.get("entry_hash", "")
        entry_prev = entry.get("prev_hash", "")

        # 1. Check prev_hash linkage
        if entry_prev != expected_prev_hash:
            break_info = {
                "index": i,
                "entry_id": entry.get("id", "?"),
                "reason": "prev_hash mismatch",
                "expected_prev": expected_prev_hash,
                "got_prev": entry_prev,
            }
            break

        # 2. Recompute HMAC and compare (any held key epoch may match)
        matched, recomputed = _entry_hash_matches_any(keys, entry, entry_prev, stored_hash)
        if not matched:
            break_info = {
                "index": i,
                "entry_id": entry.get("id", "?"),
                "reason": "hash mismatch",
                "expected_hash": recomputed,
                "got_hash": stored_hash,
            }
            break

        expected_prev_hash = stored_hash
        verified += 1

        # Show progress on large chains (human mode only)
        if (
            not args.json
            and not args.verbose
            and total >= 100
            and ((i + 1) % max(1, total // 32) == 0 or i + 1 == total)
        ):
            sys.stdout.write(f"\r  Verifying chain...  {_progress_bar(i + 1, total)}")
            sys.stdout.flush()

    intact = break_info is None

    if args.json:
        details: dict[str, Any] = {
            "file": os.path.basename(args.file),
            "total_entries": total,
            "entries_verified": verified,
            "chain_intact": intact,
            "mode": "full",
        }
        if break_info:
            details["break_at"] = break_info
        result = {
            "tool": TOOL_NAME,
            "version": __version__,
            "command": "chain",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": "valid" if intact else "broken",
            "details": details,
        }
        print(json.dumps(result, indent=2))
    else:
        # Clear progress line if used
        if total >= 100 and not args.verbose:
            sys.stdout.write("\r" + " " * 80 + "\r")
            sys.stdout.flush()

        chain_title = _bold("AI Identity \u2014 Audit Chain Verification")
        print(f"\n{chain_title}")
        print("\u2550" * 39)
        print(f"  File:         {os.path.basename(args.file)}")
        print(f"  Entries:      {total}")
        print("  Mode:         Full (chain starts at genesis)")
        print()

        if not args.verbose:
            print(f"  Verifying chain...  {_progress_bar(verified, total)}")
        print()

        if intact:
            intact_msg = _green("CHAIN INTACT \u2713")
            print(f"  Result:       {intact_msg}")
            print(f"  Verified:     {verified}/{total} entries")
        else:
            if break_info is None:
                raise RuntimeError("Internal error: chain broken but break_info is None")
            broken_msg = _red("CHAIN BROKEN \u2717")
            print(f"  Result:       {broken_msg}")
            print(f"  Verified:     {verified}/{total} entries")
            print(f"  Break at:     Entry #{break_info['index'] + 1}")
            print(f"    Entry ID:   {break_info['entry_id']}")
            if break_info["reason"] == "prev_hash mismatch":
                print(f"    Expected prev_hash: {break_info['expected_prev'][:16]}...")
                print(f"    Got:                {break_info['got_prev'][:16]}...")
            else:
                print(f"    Expected:   {break_info['expected_hash'][:16]}...")
                print(f"    Got:        {break_info['got_hash'][:16]}...")

        print()

        if (
            not intact
            and break_info["reason"] == "hash mismatch"
            and break_info["index"] == 0
            and verified == 0
        ):
            _print_wrong_key_hint(keys)

        if args.verbose and not intact and break_info:
            print(_dim("  Full values:"))
            if break_info["reason"] == "prev_hash mismatch":
                print(_dim(f"    expected_prev: {break_info['expected_prev']}"))
                print(_dim(f"    got_prev:      {break_info['got_prev']}"))
            else:
                print(_dim(f"    expected: {break_info['expected_hash']}"))
                print(_dim(f"    got:      {break_info['got_hash']}"))
            print()

    return 0 if intact else 1


def _cmd_chain_partial(
    args: argparse.Namespace, keys: list[bytes], entries: list[dict[str, Any]], total: int
) -> int:
    """Verify a partial chain export (first entry does not start at genesis)."""
    first_entry_id = entries[0].get("id", "?")
    verified = 0
    tampered_entries: list[dict[str, Any]] = []
    anchor_ok: bool | None = None  # None = no anchor supplied

    # Anchor check: if --expected-prev-hash was supplied, verify the first
    # entry's prev_hash matches before doing anything else.
    expected_prev_hash: str | None = getattr(args, "expected_prev_hash", None)
    if expected_prev_hash is not None:
        actual_first_prev = entries[0].get("prev_hash", "")
        anchor_ok = hmac.compare_digest(expected_prev_hash, actual_first_prev)

    for i, entry in enumerate(entries):
        stored_hash = entry.get("entry_hash", "")
        entry_prev = entry.get("prev_hash", "")

        # For entries after the first, verify chain linkage within the export
        if i > 0:
            expected_prev = entries[i - 1].get("entry_hash", "")
            if entry_prev != expected_prev:
                tampered_entries.append(
                    {
                        "index": i,
                        "entry_id": entry.get("id", "?"),
                        "reason": "prev_hash mismatch",
                        "expected_prev": expected_prev,
                        "got_prev": entry_prev,
                    }
                )
                continue

        # Recompute HMAC using the entry's own prev_hash (any held key epoch)
        matched, recomputed = _entry_hash_matches_any(keys, entry, entry_prev, stored_hash)
        if not matched:
            tampered_entries.append(
                {
                    "index": i,
                    "entry_id": entry.get("id", "?"),
                    "reason": "hash mismatch",
                    "stored_hash": stored_hash,
                    "computed_hash": recomputed,
                }
            )
            continue

        verified += 1

        # Show progress on large chains (human mode only)
        if (
            not args.json
            and not args.verbose
            and total >= 100
            and ((i + 1) % max(1, total // 32) == 0 or i + 1 == total)
        ):
            sys.stdout.write(f"\r  Verifying entry integrity...  {_progress_bar(i + 1, total)}")
            sys.stdout.flush()

    all_valid = len(tampered_entries) == 0
    is_single = total == 1

    if args.json:
        if all_valid:
            result_str = "entry_valid" if is_single else "partial_valid"
        else:
            result_str = "entry_tampered" if is_single else "partial_tampered"

        details: dict[str, Any] = {
            "file": os.path.basename(args.file),
            "total_entries": total,
            "entries_verified": verified,
            "chain_intact": all_valid,
            "mode": "partial",
            "partial_start_entry": first_entry_id,
        }
        if anchor_ok is not None:
            details["anchor_verified"] = anchor_ok
        if tampered_entries:
            details["tampered_entries"] = tampered_entries
        result = {
            "tool": TOOL_NAME,
            "version": __version__,
            "command": "chain",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": result_str,
            "details": details,
        }
        print(json.dumps(result, indent=2))
    else:
        # Clear progress line if used
        if total >= 100 and not args.verbose:
            sys.stdout.write("\r" + " " * 80 + "\r")
            sys.stdout.flush()

        chain_title = _bold("AI Identity \u2014 Audit Chain Verification")
        print(f"\n{chain_title}")
        print("\u2550" * 39)
        print(f"  File:         {os.path.basename(args.file)}")
        print(f"  Entries:      {total}")
        print(f"  Mode:         Partial (chain starts at entry #{first_entry_id}, not genesis)")
        if anchor_ok is True:
            anchor_msg = _green("VERIFIED \u2713")
            print(f"  Anchor:       {anchor_msg} (prev_hash matches expected)")
        elif anchor_ok is False:
            anchor_msg = _red("MISMATCH \u2717")
            print(f"  Anchor:       {anchor_msg} (prev_hash does not match --expected-prev-hash)")
        print()

        if not args.verbose:
            label = "Verifying entry integrity..."
            print(f"  {label}  {_progress_bar(total, total)}")
        print()

        if all_valid:
            if is_single:
                ok_msg = _green("ENTRY VERIFIED \u2713")
                print(f"  Result:       {ok_msg}")
                print(f"  Verified:     {verified}/{total} entries")
                print(
                    "  Note:         Entry hash matches HMAC computation.\n"
                    "                Chain linkage cannot be fully verified\n"
                    "                without preceding entries."
                )
            else:
                ok_msg = _green("PARTIAL CHAIN INTACT \u2713")
                print(f"  Result:       {ok_msg}")
                print(f"  Verified:     {verified}/{total} entries")
                print(
                    "  Note:         All entry hashes valid and chain linkage\n"
                    "                intact within this export. Full chain\n"
                    "                verification requires all entries from genesis."
                )
        else:
            tampered_msg = (
                _red("ENTRY TAMPERED \u2717") if is_single else _red("CHAIN TAMPERED \u2717")
            )
            print(f"  Result:       {tampered_msg}")
            print(f"  Verified:     {verified}/{total} entries")
            for te in tampered_entries:
                print(f"  Tampered:     Entry #{te['entry_id']}")
                if te["reason"] == "hash mismatch":
                    print(f"    Stored hash:    {te['stored_hash'][:16]}...")
                    print(f"    Computed hash:  {te['computed_hash'][:16]}...")
                else:
                    print(f"    Expected prev_hash: {te['expected_prev'][:16]}...")
                    print(f"    Got:                {te['got_prev'][:16]}...")

        print()

        if args.verbose and tampered_entries:
            print(_dim("  Full values:"))
            for te in tampered_entries:
                print(_dim(f"    Entry #{te['entry_id']}:"))
                if te["reason"] == "hash mismatch":
                    print(_dim(f"      stored:   {te['stored_hash']}"))
                    print(_dim(f"      computed: {te['computed_hash']}"))
                else:
                    print(_dim(f"      expected_prev: {te['expected_prev']}"))
                    print(_dim(f"      got_prev:      {te['got_prev']}"))
            print()

    passed = all_valid and (anchor_ok is not False)
    return 0 if passed else 1


# --- Retention tombstones (gap accounting) ---
#
# A retention policy may prune audit rows. Every pruned row leaves a
# tombstone, every batch of tombstones is a chained receipt, and the Case
# File bundle ships them as retention/tombstones.json (format spec:
# docs/forensics/retention-tombstones-in-exports.md). With --tombstones the
# per-org walk accounts for a sequence gap the same way the platform does:
# every missing sequence needs a tombstone whose entry_hash is the leaf of
# the cited checkpoint at the pruned row's index, the checkpoint's leaves
# must hash to its stated root (and the root must be signed, when a key is
# supplied), the receipt must be chained, and the last tombstone's
# entry_hash_org must link the next surviving row. Without --tombstones a
# gap is a failure, exactly as before; the flag never weakens the check.

TOMBSTONES_FORMAT = "ai-identity-retention-tombstones/v1"


def _merkle_root_over_leaves(leaves: list[bytes]) -> bytes:
    """RFC 6962 Merkle Tree Hash over raw leaf data (leaf-hashed here). Stdlib only."""
    hashes = [_merkle_leaf_hash(d) for d in leaves]

    def _root(values: list[bytes]) -> bytes:
        n = len(values)
        if n == 1:
            return values[0]
        k = 1
        while k * 2 < n:
            k *= 2
        return _merkle_node_hash(_root(values[:k]), _root(values[k:]))

    if not hashes:
        raise ValueError("merkle root requires at least one leaf")
    return _root(hashes)


def _load_tombstones(path: str, scope: dict[str, Any] | None) -> dict[str, Any]:
    """Load and index retention/tombstones.json. Exits 2 on a malformed file."""
    doc = _load_json(path)
    if not isinstance(doc, dict) or doc.get("format") != TOMBSTONES_FORMAT:
        print(
            f"Error: {os.path.basename(path)} is not a {TOMBSTONES_FORMAT} file "
            "(expected retention/tombstones.json from a Case File bundle).",
            file=sys.stderr,
        )
        sys.exit(2)
    scope_org = scope.get("org_id") if isinstance(scope, dict) else None
    if scope_org and doc.get("org_id") and str(scope_org) != str(doc.get("org_id")):
        print(
            f"Error: tombstones file is for org {doc.get('org_id')} but the export's "
            f"scope is org {scope_org}.",
            file=sys.stderr,
        )
        sys.exit(2)
    by_seq: dict[int, dict[str, Any]] = {}
    for item in doc.get("tombstones") or []:
        if isinstance(item, dict) and isinstance(item.get("org_chain_seq"), int):
            by_seq[item["org_chain_seq"]] = item
    checkpoints = {
        c.get("merkle_root"): c for c in (doc.get("checkpoints") or []) if isinstance(c, dict)
    }
    receipts = {r.get("id"): r for r in (doc.get("receipts") or []) if isinstance(r, dict)}
    return {
        "path": path,
        "by_seq": by_seq,
        "checkpoints": checkpoints,
        "receipts": receipts,
        "signature_ok": {},
        "root_ok": {},
    }


def _account_gap_with_tombstones(
    args: argparse.Namespace,
    doc: dict[str, Any],
    first_missing: int,
    next_seq: int,
) -> dict[str, Any]:
    """Reconcile sequences first_missing..next_seq-1 against the tombstones.

    Returns ``{"ok": True, "count": n, "last_entry_hash_org": hex}`` or
    ``{"ok": False, "reason": str}``. The reason names the first sequence
    that fails and why, so a report reads like the server's.
    """
    want_signature = bool(getattr(args, "pubkey", None) or getattr(args, "jwks", None))
    last_org_hash: str | None = None
    for missing in range(first_missing, next_seq):
        tomb = doc["by_seq"].get(missing)
        if tomb is None:
            return {
                "ok": False,
                "reason": (
                    f"sequence gap: seq {missing} has no retention tombstone "
                    "(rows deleted from this org's history)"
                ),
            }
        root = tomb.get("merkle_root") or ""
        cp = doc["checkpoints"].get(root)
        if cp is None:
            return {
                "ok": False,
                "reason": (
                    f"tombstone for seq {missing} cites checkpoint {root[:16]} "
                    "which the tombstones file does not carry"
                ),
            }
        if want_signature:
            if root not in doc["signature_ok"]:
                ok, payload = _verify_checkpoint_signature(args, cp.get("envelope") or {})
                doc["signature_ok"][root] = bool(ok and payload.get("merkle_root") == root)
            if not doc["signature_ok"][root]:
                return {
                    "ok": False,
                    "reason": (
                        f"tombstone for seq {missing}: checkpoint {root[:16]} signature "
                        "invalid or signed root does not match"
                    ),
                }
        if root not in doc["root_ok"]:
            try:
                leaf_bytes = [bytes.fromhex(h) for h in (cp.get("leaves") or [])]
                doc["root_ok"][root] = bool(leaf_bytes) and (
                    _merkle_root_over_leaves(leaf_bytes).hex() == root
                )
            except (ValueError, TypeError):
                doc["root_ok"][root] = False
        if not doc["root_ok"][root]:
            return {
                "ok": False,
                "reason": (
                    f"tombstone for seq {missing}: checkpoint {root[:16]} leaves do not "
                    "hash to its stated merkle_root"
                ),
            }
        ids = cp.get("audit_log_ids") or []
        audit_id = tomb.get("audit_id")
        if audit_id not in ids:
            return {
                "ok": False,
                "reason": (
                    f"tombstone for seq {missing}: audit row {audit_id} is not in the "
                    f"audit_log_ids of checkpoint {root[:16]}"
                ),
            }
        index = ids.index(audit_id)
        leaves = cp.get("leaves") or []
        if index >= len(leaves) or leaves[index] != tomb.get("entry_hash"):
            return {
                "ok": False,
                "reason": (
                    f"tombstone for seq {missing}: entry_hash does not match checkpoint "
                    f"{root[:16]} leaf at index {index}"
                ),
            }
        receipt = doc["receipts"].get(tomb.get("event_id"))
        if (
            receipt is None
            or receipt.get("event_type") != "tombstone"
            or receipt.get("audit_log_id") is None
        ):
            return {
                "ok": False,
                "reason": (
                    f"tombstone for seq {missing}: receipt event {tomb.get('event_id')} "
                    "is missing or not chained"
                ),
            }
        org_hash = tomb.get("entry_hash_org")
        if not isinstance(org_hash, str) or not org_hash:
            return {
                "ok": False,
                "reason": f"tombstone for seq {missing} carries no entry_hash_org",
            }
        last_org_hash = org_hash
    return {"ok": True, "count": next_seq - first_missing, "last_entry_hash_org": last_org_hash}


def _cmd_chain_org(
    args: argparse.Namespace,
    keys: list[bytes],
    entries: list[dict[str, Any]],
    total: int,
    slice_scope: str | None = None,
) -> int:
    """Verify the per-org HMAC chain from an exported report.

    Org-scoped export: a time-windowed slice of one org's chain — the
    starting ``org_chain_seq`` may not be 1, but within the slice the
    sequence must be contiguous (no gaps = no deletions) and the chain
    linkage must hold via ``prev_hash_org``/``entry_hash_org``.

    Agent- or incident-scoped export (``slice_scope`` is "agent" or
    "incident"): a *sparse* slice. Other agents or unrelated activity
    legitimately own the intervening sequence numbers, so a gap is
    NOT evidence of deletion. Mirrors the server-side rule
    (common/audit/writer.py verify_chain): per-row hash recomputation
    always runs; linkage is enforced only across consecutive sequence
    numbers, and each gap re-anchors the window. Completeness (no deleted
    rows) can only be proven by an org-scope export.

    Key epochs: each entry may carry ``key_fingerprint`` — the fingerprint
    of the HMAC key it was hashed under. Entries whose fingerprint matches
    none of the supplied keys (e.g. rows written under the platform key
    before the org's key existed) are reported as **not covered by your
    key(s)** — an honest partial result — rather than as tampering. The
    structural checks (sequence + linkage) still run on every entry.

    Sorts by ``org_chain_seq`` defensively in case the export ordering
    differs.
    """
    entries = sorted(entries, key=lambda e: e["org_chain_seq"])
    keymap = {_key_fingerprint(k): k for k in keys}
    verified = 0
    gaps_reanchored = 0
    tombstones_path = getattr(args, "tombstones", None)
    scope_for_tombstones = _load_chain_entries(args.file)[1] if tombstones_path else None
    tombstones_doc = (
        _load_tombstones(tombstones_path, scope_for_tombstones) if tombstones_path else None
    )
    tombstoned = 0
    foreign_epochs: dict[str, int] = {}  # fingerprint → entry count not covered by held keys
    break_info: dict[str, Any] | None = None
    expected_seq: int | None = None
    expected_prev_hash: str | None = None

    for i, entry in enumerate(entries):
        seq = entry["org_chain_seq"]
        stored_hash = entry.get("entry_hash_org", "")
        entry_prev = entry.get("prev_hash_org", "")

        # First entry anchors the window — accept its seq and prev_hash_org
        if expected_seq is None:
            expected_seq = seq
            expected_prev_hash = entry_prev
        else:
            if seq != expected_seq:
                if slice_scope:
                    # Rows in between belong to other agents or other
                    # activity in the org: re-anchor the window here.
                    gaps_reanchored += 1
                    expected_prev_hash = entry_prev
                else:
                    accounted: dict[str, Any] | None = None
                    if tombstones_doc is not None and seq > expected_seq:
                        accounted = _account_gap_with_tombstones(
                            args, tombstones_doc, expected_seq, seq
                        )
                    if accounted is not None and accounted["ok"]:
                        # Retention, with receipts: bridge the gap through the
                        # tombstones and let the next row's prev_hash_org
                        # confirm the bridge below.
                        tombstoned += accounted["count"]
                        expected_prev_hash = accounted["last_entry_hash_org"]
                        expected_seq = seq
                    else:
                        break_info = {
                            "index": i,
                            "entry_id": entry.get("id", "?"),
                            "reason": (
                                accounted["reason"]
                                if accounted is not None
                                else "sequence gap (rows deleted from this org's history)"
                            ),
                            "expected_seq": expected_seq,
                            "got_seq": seq,
                        }
                        break
            if entry_prev != expected_prev_hash:
                break_info = {
                    "index": i,
                    "entry_id": entry.get("id", "?"),
                    "reason": "prev_hash_org mismatch",
                    "expected_prev": expected_prev_hash,
                    "got_prev": entry_prev,
                }
                break

        entry_fp = entry.get("key_fingerprint")
        if entry_fp and entry_fp not in keymap:
            # Recorded under a key epoch we don't hold — its hash cannot be
            # recomputed with the supplied keys, so this is a coverage gap,
            # not evidence of tampering. Linkage continues over the stored
            # hash, so structure is still fully checked.
            foreign_epochs[entry_fp] = foreign_epochs.get(entry_fp, 0) + 1
            expected_prev_hash = stored_hash
            expected_seq = seq + 1
            continue

        # Recompute entry_hash_org and compare. _compute_entry_hash uses
        # the same canonical payload — we just pass prev_hash_org as the
        # chain field. With a recorded fingerprint we know the exact key;
        # legacy entries without one may match any held key.
        if entry_fp:
            recomputed = _compute_entry_hash(keymap[entry_fp], entry, entry_prev)
            matched = hmac.compare_digest(recomputed, stored_hash)
        else:
            matched, recomputed = _entry_hash_matches_any(keys, entry, entry_prev, stored_hash)
        if not matched:
            break_info = {
                "index": i,
                "entry_id": entry.get("id", "?"),
                "reason": "hash mismatch",
                "expected_hash": recomputed,
                "got_hash": stored_hash,
                "entry_key_fingerprint": entry_fp,
            }
            break

        expected_prev_hash = stored_hash
        expected_seq = seq + 1
        verified += 1

    intact = break_info is None
    unverified = sum(foreign_epochs.values())
    # Zero coverage — the supplied key(s) match no entry's epoch at all.
    # Structure may be intact, but NOTHING was cryptographically verified;
    # reporting that as a pass would let a typo'd key masquerade as a
    # successful verification. Distinct result, non-zero exit.
    no_coverage = intact and unverified > 0 and verified == 0
    partial = intact and unverified > 0 and verified > 0

    if args.json:
        if not intact:
            result_str = "broken"
        elif no_coverage:
            result_str = "no_key_coverage"
        elif partial:
            result_str = "valid_partial_coverage"
        else:
            result_str = "valid"
        details: dict[str, Any] = {
            "file": os.path.basename(args.file),
            "total_entries": total,
            "entries_verified": verified,
            "entries_not_covered_by_keys": unverified,
            "chain_intact": intact,
            "mode": f"per-org-{slice_scope}-slice" if slice_scope else "per-org",
            "supplied_key_fingerprints": sorted(keymap),
            "seq_range": (
                [entries[0]["org_chain_seq"], entries[-1]["org_chain_seq"]] if entries else None
            ),
        }
        if slice_scope:
            details["gaps_reanchored"] = gaps_reanchored
        details["tombstoned_entries"] = tombstoned
        if tombstones_doc is not None:
            details["tombstones_file"] = os.path.basename(tombstones_doc["path"])
            details["tombstone_checkpoint_signatures_verified"] = bool(
                getattr(args, "pubkey", None) or getattr(args, "jwks", None)
            )
        if foreign_epochs:
            details["uncovered_key_epochs"] = foreign_epochs
        if break_info:
            details["break_at"] = break_info
        result = {
            "tool": TOOL_NAME,
            "version": __version__,
            "command": "chain",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": result_str,
            "details": details,
        }
        print(json.dumps(result, indent=2))
    else:
        chain_title = _bold("AI Identity — Per-Org Audit Chain Verification")
        print(f"\n{chain_title}")
        print("═" * 47)
        print(f"  File:         {os.path.basename(args.file)}")
        print(f"  Entries:      {total}")
        if entries:
            print(f"  Seq range:    {entries[0]['org_chain_seq']} → {entries[-1]['org_chain_seq']}")
        if slice_scope:
            print(
                f"  Mode:         {slice_scope.capitalize()} slice (row integrity + "
                "intra-run linkage;"
            )
            print("                completeness proof requires an org-scope export)")
            if gaps_reanchored:
                owners = "other agents own" if slice_scope == "agent" else "other activity owns"
                print(
                    f"  Note:         {gaps_reanchored} sequence gap(s) re-anchored — "
                    f"{owners} those rows"
                )
        else:
            print("  Mode:         Per-org (tenant-scoped completeness proof)")
        if tombstoned:
            print(f"  Pruned rows:  {tombstoned} accounted for by retention tombstones")
            if not (getattr(args, "pubkey", None) or getattr(args, "jwks", None)):
                print(
                    "                (checkpoint signatures not verified: pass --jwks or\n"
                    "                --pubkey to check the cited checkpoints' signatures)"
                )
        print()
        if intact and not partial and not no_coverage:
            print(f"  Result:       {_green('CHAIN INTACT ✓')}")
            print(f"  Verified:     {verified}/{total} entries")
        elif no_coverage:
            print(f"  Result:       {_red('NOT VERIFIED ✗')} (no key coverage)")
            print(f"  Verified:     0/{total} entries")
            fps = ", ".join(sorted(foreign_epochs))
            print(f"  Key epochs:   entries were recorded under: {fps}")
            print(
                "                None of the supplied keys match any entry's key epoch,\n"
                "                so nothing could be cryptographically verified (sequence\n"
                "                and linkage structure are consistent). This is a key\n"
                "                problem, not proof of tampering — see below."
            )
        elif intact:
            print(f"  Result:       {_green('CHAIN INTACT ✓')} (partial key coverage)")
            print(f"  Verified:     {verified}/{total} entries with your key(s)")
            fps = ", ".join(sorted(foreign_epochs))
            print(f"  Not covered:  {unverified} entries from earlier key epoch(s): {fps}")
            print(
                "                These were recorded before your current key existed (or\n"
                "                under a retired key you did not supply with --key), so\n"
                "                your key cannot recompute their hashes. Sequence and\n"
                "                linkage checks passed for ALL entries; the uncovered\n"
                "                hashes can be verified by AI Identity or independently\n"
                "                via evidence-anchor public proofs (see README)."
            )
        else:
            assert break_info is not None
            print(f"  Result:       {_red('CHAIN BROKEN ✗')}")
            print(f"  Verified:     {verified}/{total} entries")
            print(f"  Break at:     Entry #{break_info['index'] + 1}")
            print(f"    Reason:     {break_info['reason']}")
        print()
        wrong_key_shape = no_coverage or (
            not intact
            and break_info is not None
            and break_info["reason"] == "hash mismatch"
            and break_info["index"] == 0
            and verified == 0
            and not break_info.get("entry_key_fingerprint")
        )
        if wrong_key_shape:
            _print_wrong_key_hint(keys)
    return 0 if intact and not no_coverage else 1


def cmd_chain(args: argparse.Namespace) -> int:
    """Verify the HMAC audit chain (per-org, full, or partial)."""
    keys = _get_hmac_keys(args)
    entries, scope = _load_chain_entries(args.file)
    total = len(entries)
    # agent and incident exports are sparse slices of the org chain; only an
    # org-scope export claims completeness (export-bundle-format.md 7.1 step 6).
    scope_type = scope.get("type") if isinstance(scope, dict) else None
    slice_scope = scope_type if scope_type in ("agent", "incident") else None

    if total == 0:
        if args.json:
            result = {
                "tool": TOOL_NAME,
                "version": __version__,
                "command": "chain",
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "result": "valid",
                "details": {
                    "file": os.path.basename(args.file),
                    "total_entries": 0,
                    "entries_verified": 0,
                    "chain_intact": True,
                    "mode": "full",
                },
            }
            print(json.dumps(result, indent=2))
        else:
            chain_title = _bold("AI Identity \u2014 Audit Chain Verification")
            print(f"\n{chain_title}")
            print("\u2550" * 39)
            print(f"  File:         {os.path.basename(args.file)}")
            print("  Entries:      0")
            print()
            intact_msg = _green("CHAIN INTACT \u2713")
            print(f"  Result:       {intact_msg} (empty)")
            print()
        return 0

    # Prefer the per-org chain when the export carries it — that's the
    # tenant-scoped completeness proof. Older exports without the
    # org-chain fields fall through to the legacy global path.
    if not getattr(args, "global_chain", False) and _entries_have_org_chain(entries):
        return _cmd_chain_org(args, keys, entries, total, slice_scope=slice_scope)

    # Legacy / fallback: global chain. Detect partial export (first
    # entry's prev_hash is not GENESIS) → use partial verify.
    is_partial = entries[0].get("prev_hash", "") != GENESIS
    if is_partial:
        return _cmd_chain_partial(args, keys, entries, total)
    return _cmd_chain_full(args, keys, entries, total)


# ── Attestation verification (DSSE + ECDSA) ────────────────────────────
#
# Unlike the HMAC-only `report` and `chain` commands, the public-key
# commands (`attestation`, `inclusion-proof`) need asymmetric crypto. We
# rely on the `cryptography` package for ECDSA verification — importing
# it lazily inside those commands so that `report` and `chain` continue
# to work with a stdlib-only install.


def _require_cryptography(command: str) -> None:
    """Exit(2) with an install hint if the `cryptography` package is missing.

    Must be called at the top of every command that touches ECDSA, before
    any bare `from cryptography...` import on its path — otherwise a
    stdlib-only install gets a raw ModuleNotFoundError traceback instead
    of this message.
    """
    try:
        from cryptography.hazmat.primitives.asymmetric import ec  # noqa: F401
    except ImportError:
        print(
            f"Error: The `{command}` command requires the `cryptography` "
            "package.\n"
            "\n"
            "Install it with:\n"
            "\n"
            "  pip install cryptography\n"
            "\n"
            "(The `report` and `chain` commands are stdlib-only and work "
            "without this dependency.)",
            file=sys.stderr,
        )
        sys.exit(2)


# JWK curve name -> (cryptography curve class, digest class). The curve fixes
# the digest, so a signature made with the other digest never verifies. P-256
# stays for evidence already issued; NIST ends new P-256 signatures after 2027.
_EC_CURVES = {"P-256": ("SECP256R1", "SHA256"), "P-384": ("SECP384R1", "SHA384")}
_EC_CURVE_NAMES = " or ".join(_EC_CURVES)


def _ec_curve(crv: Any) -> Any:
    """The curve object for a JWK ``crv``, or None if it is not supported."""
    from cryptography.hazmat.primitives.asymmetric import ec

    if not isinstance(crv, str) or crv not in _EC_CURVES:
        return None
    return getattr(ec, _EC_CURVES[crv][0])()


def _ecdsa_algorithm(public_key: Any) -> Any:
    """The ECDSA algorithm for a key's curve, or None if the key is not supported."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    if isinstance(public_key, ec.EllipticCurvePublicKey):
        for curve, digest in _EC_CURVES.values():
            if isinstance(public_key.curve, getattr(ec, curve)):
                return ec.ECDSA(getattr(hashes, digest)())
    return None


def _base64_decode(value: str, field: str) -> bytes:
    """Strict base64 decode; raises usage error on bad input."""
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error) as exc:  # type: ignore[attr-defined]
        print(f"Error: {field} is not valid base64: {exc}", file=sys.stderr)
        sys.exit(2)


def _b64url_decode(value: str, field: str) -> bytes:
    """Decode base64url (JWK) with optional missing padding."""
    pad = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + pad)
    except (ValueError, base64.binascii.Error) as exc:  # type: ignore[attr-defined]
        print(f"Error: {field} is not valid base64url: {exc}", file=sys.stderr)
        sys.exit(2)


def _dsse_pae(payload_type: str, payload_bytes: bytes) -> bytes:
    """DSSE Pre-Authentication Encoding.

    Must match ``common.schemas.forensic_attestation.pae`` byte-for-byte.
    Any divergence here silently breaks verification — keep the two
    implementations in lockstep.
    """
    type_bytes = payload_type.encode("utf-8")
    return (
        DSSE_PREAMBLE
        + b" "
        + str(len(type_bytes)).encode("ascii")
        + b" "
        + type_bytes
        + b" "
        + str(len(payload_bytes)).encode("ascii")
        + b" "
        + payload_bytes
    )


def _load_public_key(args: argparse.Namespace, envelope_kid: str):
    """Resolve the public key used to verify the envelope.

    Two sources, mutually exclusive:

    * ``--pubkey <PEM file>`` — single local PEM (e.g. a pinned copy
      for the key that signed this envelope). No kid cross-check —
      if you passed a specific PEM, we trust you know which key it is.
    * ``--jwks <JSON file>`` — a JWKS document (as served by
      ``/.well-known/ai-identity-public-keys.json``). We match on
      ``kid`` against the envelope's signature keyid.

    Returns the cryptography public key object. Exits with code 2 on
    any configuration error so the caller never needs to guard against
    ``None``.
    """
    _require_cryptography(getattr(args, "command", None) or "attestation")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    if args.pubkey and args.jwks:
        print(
            "Error: --pubkey and --jwks are mutually exclusive; pick one.",
            file=sys.stderr,
        )
        sys.exit(2)
    if not args.pubkey and not args.jwks:
        print(
            "Error: Provide a verification key via --pubkey <pem-file> or --jwks <jwks.json>.",
            file=sys.stderr,
        )
        sys.exit(2)

    if args.pubkey:
        try:
            with open(args.pubkey, "rb") as f:
                pem_bytes = f.read()
        except FileNotFoundError:
            print(f"Error: Public key file not found: {args.pubkey}", file=sys.stderr)
            sys.exit(2)
        try:
            public_key = serialization.load_pem_public_key(pem_bytes)
        except ValueError as exc:
            print(f"Error: Could not parse PEM public key: {exc}", file=sys.stderr)
            sys.exit(2)
        if _ecdsa_algorithm(public_key) is None:
            print(
                f"Error: Public key is not an EC {_EC_CURVE_NAMES} key.",
                file=sys.stderr,
            )
            sys.exit(2)
        return public_key

    # JWKS path ---------------------------------------------------------
    jwks = _load_json(args.jwks)
    if not isinstance(jwks, dict) or "keys" not in jwks:
        print(
            "Error: JWKS file does not look like a JWK Set "
            "(expected an object with a 'keys' array).",
            file=sys.stderr,
        )
        sys.exit(2)

    match = None
    for jwk in jwks["keys"]:
        if jwk.get("kid") == envelope_kid:
            match = jwk
            break
    if match is None:
        available = [k.get("kid", "<no-kid>") for k in jwks["keys"]]
        print(
            f"Error: JWKS has no key with kid={envelope_kid!r}.\nAvailable kids: {available}",
            file=sys.stderr,
        )
        sys.exit(1)

    curve = _ec_curve(match.get("crv"))
    if match.get("kty") != "EC" or curve is None:
        print(
            f"Error: JWK kid={envelope_kid!r} is not an EC {_EC_CURVE_NAMES} key "
            f"(kty={match.get('kty')!r}, crv={match.get('crv')!r}).",
            file=sys.stderr,
        )
        sys.exit(1)

    x_bytes = _b64url_decode(match["x"], field=f"JWK kid={envelope_kid!r} x")
    y_bytes = _b64url_decode(match["y"], field=f"JWK kid={envelope_kid!r} y")
    numbers = ec.EllipticCurvePublicNumbers(
        x=int.from_bytes(x_bytes, "big"),
        y=int.from_bytes(y_bytes, "big"),
        curve=curve,
    )
    return numbers.public_key()


def cmd_attestation(args: argparse.Namespace) -> int:
    """Verify a forensic attestation DSSE envelope."""
    _require_cryptography("attestation")
    envelope = _load_json(args.file)

    # Shape check — fail fast with a precise message rather than a
    # generic KeyError deep inside the verify path.
    if not isinstance(envelope, dict):
        print("Error: Envelope must be a JSON object.", file=sys.stderr)
        sys.exit(2)

    # GET /api/v1/sessions/{id}/attestation returns the envelope wrapped
    # in an AttestationResponse ({id, org_id, ..., envelope: {...}}).
    # Accept that shape directly so a saved API response verifies as-is.
    unwrapped = False
    if "payloadType" not in envelope and isinstance(envelope.get("envelope"), dict):
        inner = envelope["envelope"]
        if "payloadType" in inner and "payload" in inner:
            envelope = inner
            unwrapped = True

    if envelope.get("payloadType") != ATTESTATION_PAYLOAD_TYPE:
        print(
            f"Error: Unexpected payloadType: {envelope.get('payloadType')!r} "
            f"(expected {ATTESTATION_PAYLOAD_TYPE!r}).",
            file=sys.stderr,
        )
        return 1
    signatures = envelope.get("signatures") or []
    if len(signatures) != 1:
        print(
            f"Error: Expected exactly 1 signature, got {len(signatures)}.",
            file=sys.stderr,
        )
        return 1

    sig_entry = signatures[0]
    envelope_kid = sig_entry.get("keyid", "")
    if not envelope_kid:
        print("Error: Signature is missing keyid.", file=sys.stderr)
        return 1

    public_key = _load_public_key(args, envelope_kid)

    payload_bytes = _base64_decode(envelope.get("payload", ""), field="envelope.payload")
    signature_der = _base64_decode(sig_entry.get("sig", ""), field="signature.sig")

    # Parse the payload JSON (without re-canonicalizing — we verify over
    # the bytes that were actually signed, not a round-tripped copy).
    try:
        payload = json.loads(payload_bytes)
    except json.JSONDecodeError as exc:
        print(f"Error: payload is not valid JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(payload, dict):
        print("Error: payload JSON is not an object.", file=sys.stderr)
        return 1

    schema_version = payload.get("schema_version")
    if schema_version != ATTESTATION_SCHEMA_VERSION:
        print(
            f"Error: Unsupported schema_version: {schema_version!r} "
            f"(this CLI only understands v{ATTESTATION_SCHEMA_VERSION}).",
            file=sys.stderr,
        )
        return 1

    # Range sanity — cheap and catches obviously-malformed payloads
    # before we invest in the ECDSA verify.
    first_id = payload.get("first_audit_id")
    last_id = payload.get("last_audit_id")
    event_count = payload.get("event_count")
    range_ok = (
        isinstance(first_id, int)
        and isinstance(last_id, int)
        and isinstance(event_count, int)
        and last_id >= first_id
        and event_count >= 1
    )
    if not range_ok:
        print(
            "Error: Payload range fields are missing or inconsistent "
            "(first_audit_id / last_audit_id / event_count).",
            file=sys.stderr,
        )
        return 1

    # Signature verify --------------------------------------------------
    from cryptography.exceptions import InvalidSignature

    signing_input = _dsse_pae(ATTESTATION_PAYLOAD_TYPE, payload_bytes)
    sig_valid = True
    sig_error: str | None = None
    try:
        public_key.verify(signature_der, signing_input, _ecdsa_algorithm(public_key))
    except InvalidSignature:
        sig_valid = False
        sig_error = "signature does not verify against the supplied public key"
    except Exception as exc:  # pragma: no cover — defensive
        sig_valid = False
        sig_error = f"verify raised: {exc}"

    # Output ------------------------------------------------------------
    details = {
        "file": os.path.basename(args.file),
        "payload_type": ATTESTATION_PAYLOAD_TYPE,
        "schema_version": schema_version,
        "signer_key_id": payload.get("signer_key_id"),
        "envelope_keyid": envelope_kid,
        "session_id": payload.get("session_id"),
        "org_id": payload.get("org_id"),
        "first_audit_id": first_id,
        "last_audit_id": last_id,
        "event_count": event_count,
        "evidence_chain_hash": payload.get("evidence_chain_hash"),
        "session_start": payload.get("session_start"),
        "session_end": payload.get("session_end"),
        "signed_at": payload.get("signed_at"),
        "signature_valid": sig_valid,
    }
    if unwrapped:
        details["unwrapped_envelope"] = True
    if sig_error:
        details["signature_error"] = sig_error

    if args.json:
        result = {
            "tool": TOOL_NAME,
            "version": __version__,
            "command": "attestation",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": "valid" if sig_valid else "invalid",
            "details": details,
        }
        print(json.dumps(result, indent=2))
    else:
        title = _bold("AI Identity \u2014 Attestation Verification")
        print(f"\n{title}")
        print("\u2550" * 41)
        print(f"  File:         {details['file']}")
        if unwrapped:
            print(
                _dim(
                    "                (API response detected \u2014 verifying its `envelope` field)"
                )
            )
        print(f"  Schema:       v{schema_version}")
        print(f"  Key ID:       {details['signer_key_id']}")
        print(f"  Session:      {details['session_id']}")
        print(f"  Org:          {details['org_id']}")
        print(
            f"  Audit range:  {first_id}..{last_id} "
            f"({event_count} event{'s' if event_count != 1 else ''})"
        )
        print(f"  Chain hash:   {details['evidence_chain_hash']}")
        print(f"  Signed at:    {details['signed_at']}")
        print()
        if sig_valid:
            ok_msg = _green("VALID \u2713")
            print(f"  Signature:    {ok_msg}")
        else:
            bad_msg = _red("INVALID \u2717")
            print(f"  Signature:    {bad_msg}")
            if sig_error:
                print(f"                {_dim(sig_error)}")
        print()

        if args.verbose:
            print(_dim(f"  payloadType:     {envelope.get('payloadType')}"))
            print(_dim(f"  signing keyid:   {envelope_kid}"))
            print(_dim(f"  signature bytes: {len(signature_der)} (DER)"))
            print(_dim(f"  payload bytes:   {len(payload_bytes)} (canonical JSON)"))
            print()

    return 0 if sig_valid else 1


# ── CLI argument parsing ────────────────────────────────────────────────


# ── Evidence Anchor: Merkle inclusion-proof verification ───────────────
#
# Verifies that a single audit event is committed to a signed Merkle
# checkpoint, using ONLY the public key + SHA-256 — no shared secret. The
# checkpoint signature reuses the same DSSE/ECDSA path as `attestation`;
# the Merkle math below is a byte-for-byte port of
# ``common.forensic.merkle`` (RFC 6962 §2.1.1). Keep the two in lockstep.

CHECKPOINT_PAYLOAD_TYPE = "application/vnd.ai-identity.anchor-checkpoint+json"


def _merkle_leaf_hash(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _merkle_node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _merkle_verify_inclusion(
    leaf_data: bytes, index: int, tree_size: int, proof: list[bytes], root: bytes
) -> bool:
    """RFC 6962 §2.1.1 inclusion-proof check. O(log N), stdlib only."""
    if tree_size <= 0 or not 0 <= index < tree_size:
        return False
    fn = index
    sn = tree_size - 1
    r = _merkle_leaf_hash(leaf_data)
    for p in proof:
        if sn == 0:
            return False
        if (fn & 1) or fn == sn:
            r = _merkle_node_hash(p, r)
            if not (fn & 1):
                while True:
                    fn >>= 1
                    sn >>= 1
                    if (fn & 1) or fn == 0:
                        break
        else:
            r = _merkle_node_hash(r, p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and hmac.compare_digest(r, root)


def _verify_checkpoint_signature(args: argparse.Namespace, envelope: dict):
    """Verify a checkpoint DSSE envelope's ECDSA signature.

    Returns ``(ok, payload_dict)``. ``ok`` is False (with a printed reason)
    on any structural or cryptographic failure.
    """
    from cryptography.exceptions import InvalidSignature

    if envelope.get("payloadType") != CHECKPOINT_PAYLOAD_TYPE:
        print(_red(f"  ✗ unexpected payloadType: {envelope.get('payloadType')!r}"))
        return False, {}
    sigs = envelope.get("signatures") or []
    if len(sigs) != 1:
        print(_red(f"  ✗ expected exactly 1 signature, got {len(sigs)}"))
        return False, {}

    payload_bytes = _base64_decode(envelope.get("payload", ""), field="checkpoint payload")
    signature_der = _base64_decode(sigs[0].get("sig", ""), field="checkpoint signature")
    public_key = _load_public_key(args, sigs[0].get("keyid", ""))

    signing_input = _dsse_pae(CHECKPOINT_PAYLOAD_TYPE, payload_bytes)
    try:
        public_key.verify(signature_der, signing_input, _ecdsa_algorithm(public_key))
    except InvalidSignature:
        print(_red("  ✗ checkpoint signature verification failed"))
        return False, {}
    try:
        payload = json.loads(payload_bytes)
    except json.JSONDecodeError:
        print(_red("  ✗ checkpoint payload is not valid JSON"))
        return False, {}
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        version = payload.get("schema_version") if isinstance(payload, dict) else None
        print(_red(f"  x unsupported checkpoint schema_version {version!r} (expected 1)"))
        return False, {}
    return True, payload


def cmd_inclusion_proof(args: argparse.Namespace) -> int:
    """Verify Merkle inclusion proofs against signed checkpoints (public key only)."""
    _require_cryptography("inclusion-proof")
    checkpoints = _load_json(args.checkpoints)
    proofs_doc = _load_json(args.proofs)
    proofs = proofs_doc.get("proofs", []) if isinstance(proofs_doc, dict) else proofs_doc
    pending = proofs_doc.get("pending", []) if isinstance(proofs_doc, dict) else []

    if not isinstance(checkpoints, list) or not proofs:
        print(_red("Error: no checkpoints or proofs to verify."), file=sys.stderr)
        return 2

    # Verify each checkpoint's signature ONCE, and bind the signed root to the
    # root the proofs reference (a signature over a different root is useless).
    verified_roots: dict[str, bool] = {}
    signed_tree_sizes: dict[str, Any] = {}
    for cp in checkpoints:
        root = cp.get("merkle_root", "")
        print(_bold(f"Checkpoint {root[:16]}…"))
        ok, payload = _verify_checkpoint_signature(args, cp.get("envelope", {}))
        if ok and payload.get("merkle_root") != root:
            print(_red("  ✗ signed root does not match the checkpoint's stated root"))
            ok = False
        if ok:
            print(_green("  ✓ signature valid"))
            signed_tree_sizes[root] = payload.get("tree_size")
        verified_roots[root] = ok

    all_ok = True
    print()
    for p in proofs:
        root = p.get("merkle_root", "")
        sig_ok = verified_roots.get(root, False)
        # The proof's tree_size is unsigned; it must be the size the checkpoint signed.
        size_ok = sig_ok and p["tree_size"] == signed_tree_sizes.get(root)
        incl_ok = size_ok and _merkle_verify_inclusion(
            bytes.fromhex(p["entry_hash"]),
            p["index"],
            p["tree_size"],
            [bytes.fromhex(h) for h in p["proof"]],
            bytes.fromhex(root),
        )
        label = f"event #{p.get('audit_id')} (entry {p['entry_hash'][:12]}…)"
        if sig_ok and not size_ok:
            label += " - tree_size differs from the signed checkpoint"
        print(f"  {_green('✓ VERIFIED') if incl_ok else _red('✗ NOT VERIFIED')}  {label}")
        all_ok = all_ok and incl_ok

    if pending:
        print()
        print(_dim(f"  note: {len(pending)} exported event(s) not yet anchored to a checkpoint."))

    print()
    if all_ok:
        print(
            _green(_bold("INCLUSION VERIFIED")) + f" — {len(proofs)} event(s) provably committed."
        )
        return 0
    print(_red(_bold("INCLUSION NOT VERIFIED")) + " — one or more events failed.")
    return 1


# -- Case File bundle verification (bundle formats v1 and v2) -------------
#
# Implements docs/forensics/export-bundle-format.md sections 7.1 to 7.5: one
# command that reads a whole Case File (ZIP or extracted directory) and reports
# each verification tier separately. Every bundle-only rule lives here; the
# report/chain/attestation/inclusion-proof subcommands keep their verdicts.

# Format -> curves its signatures may use (spec section 8.1). v1 stays P-256
# only, so a v1 bundle always verifies with CLI 1.6.0 as well.
BUNDLE_FORMATS = {
    "ai-identity-case-file/v1": ("P-256",),
    "ai-identity-case-file/v2": ("P-256", "P-384"),
}
MANIFEST_PAYLOAD_TYPE = "application/vnd.ai-identity.case-file-manifest+json"
MANIFEST_PATH = "manifest.json"
BUNDLE_SCOPES = ("org", "agent", "incident")
EXIT_NOT_VERIFIED = 3  # nothing rejected, but Tier P is not VERIFIED (pre-v1)

# Roles with a fixed path inside the ZIP. The report's name varies
# (case-file-<short>-<date>.json), so it is matched by pattern instead.
_BUNDLE_ROLE_PATHS = {
    "verifier": "ai_identity_verify.py",
    "runner": "verify.command",
    "readme": "README.md",
    "checkpoints": "evidence-anchor/checkpoints.json",
    "proofs": "evidence-anchor/inclusion-proofs.json",
    "tombstones": "retention/tombstones.json",
}

# OS metadata a desktop adds to an extracted folder. Ignored in directory
# mode only; a ZIP must match the signed inventory exactly.
_BUNDLE_DIR_IGNORED = (".DS_Store",)


class _BundleRejectError(Exception):
    """A failed check: the tier is REJECTED, naming the artifact and why."""

    def __init__(self, artifact: str, reason: str) -> None:
        super().__init__(f"{artifact}: {reason}")
        self.artifact = artifact
        self.reason = reason


def _is_case_file_name(path: str) -> bool:
    return "/" not in path and path.startswith("case-file-") and path.endswith(".json")


def _check_bundle_member_name(name: str) -> None:
    """Spec section 3, ZIP hygiene: relative paths only, no traversal."""
    segments = name.split("/")
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or ":" in segments[0]
        or any(seg in ("", ".", "..") for seg in segments)
    ):
        raise _BundleRejectError("container", f"unsafe entry path {name!r}")


def _read_bundle(path: str) -> dict[str, bytes]:
    """Read every file of a Case File bundle (ZIP or extracted directory) into memory.

    Nothing is extracted to disk, so a hostile entry name can never write
    outside the working directory; the hygiene rules are still enforced so
    a malformed bundle is rejected rather than tolerated. Usage problems
    (missing path, not a ZIP) exit 2; hygiene violations raise _BundleRejectError.
    """
    import stat
    import zipfile

    files: dict[str, bytes] = {}
    if os.path.isdir(path):
        root = os.path.abspath(path)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            for name in dirnames + filenames:
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if os.path.islink(full):
                    raise _BundleRejectError("container", f"symlink {rel!r} in bundle directory")
            dirnames.sort()
            for name in sorted(filenames):
                if name in _BUNDLE_DIR_IGNORED:
                    continue
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                with open(full, "rb") as f:
                    files[rel] = f.read()
        return files

    if not os.path.exists(path):
        print(f"Error: Bundle not found: {path}", file=sys.stderr)
        sys.exit(2)
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        print(
            f"Error: {path} is neither a ZIP file nor a directory (expected a Case File bundle).",
            file=sys.stderr,
        )
        sys.exit(2)
    with archive:
        for info in archive.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            _check_bundle_member_name(name)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise _BundleRejectError("container", f"symlink entry {name!r}")
            if name in files:
                raise _BundleRejectError("container", f"duplicate entry {name!r}")
            files[name] = archive.read(info)
    return files


def _bundle_json(files: dict[str, bytes], path: str) -> Any:
    try:
        return json.loads(files[path].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _BundleRejectError(path, f"not valid JSON ({exc})") from None


def _hex_bytes(value: Any, artifact: str, field: str, length: int | None = 32) -> bytes:
    """Decode a hex digest field; a malformed one is a rejection, not a crash."""
    try:
        raw = bytes.fromhex(value) if isinstance(value, str) else None
    except ValueError:
        raw = None
    if raw is None or (length is not None and len(raw) != length):
        raise _BundleRejectError(artifact, f"{field} is not a {length}-byte hex digest")
    return raw


class _PublicKeyRing:
    """Public keys for the bundle's DSSE checks: a JWKS matched by kid, or one pinned PEM.

    Loaded once per run. Configuration problems exit 2 (usage); an envelope
    naming a kid the JWKS does not hold is a rejection of that envelope.
    """

    def __init__(self, args: argparse.Namespace) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        self._ec = ec
        self._pinned = None
        self._jwks: dict[str, dict[str, Any]] = {}
        self._format: str | None = None
        if args.pubkey and args.jwks:
            print("Error: --pubkey and --jwks are mutually exclusive; pick one.", file=sys.stderr)
            sys.exit(2)
        if args.pubkey:
            try:
                with open(args.pubkey, "rb") as f:
                    pinned = serialization.load_pem_public_key(f.read())
            except FileNotFoundError:
                print(f"Error: Public key file not found: {args.pubkey}", file=sys.stderr)
                sys.exit(2)
            except ValueError as exc:
                print(f"Error: Could not parse PEM public key: {exc}", file=sys.stderr)
                sys.exit(2)
            if _ecdsa_algorithm(pinned) is None:
                print(f"Error: Public key is not an EC {_EC_CURVE_NAMES} key.", file=sys.stderr)
                sys.exit(2)
            self._pinned = pinned
            return
        jwks = _load_json(args.jwks)
        if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
            print(
                "Error: JWKS file does not look like a JWK Set "
                "(expected an object with a 'keys' array).",
                file=sys.stderr,
            )
            sys.exit(2)
        for jwk in jwks["keys"]:
            if isinstance(jwk, dict) and isinstance(jwk.get("kid"), str):
                self._jwks[jwk["kid"]] = jwk

    def require_format(self, bundle_format: str) -> None:
        """From here on, refuse keys on a curve ``bundle_format`` does not allow."""
        self._format = bundle_format

    def resolve(self, kid: Any, artifact: str):
        key = self._find(kid, artifact)
        if self._format is not None:
            allowed = BUNDLE_FORMATS[self._format]
            if not any(isinstance(key.curve, type(_ec_curve(crv))) for crv in allowed):
                raise _BundleRejectError(
                    artifact,
                    f"signed on {key.curve.name}, but format {self._format!r} "
                    f"allows only {' or '.join(allowed)}",
                )
        return key

    def _find(self, kid: Any, artifact: str):
        if self._pinned is not None:
            return self._pinned
        jwk = self._jwks.get(kid) if isinstance(kid, str) else None
        if jwk is None:
            raise _BundleRejectError(artifact, f"signature keyid {kid!r} is not in the JWKS")
        curve = _ec_curve(jwk.get("crv"))
        if jwk.get("kty") != "EC" or curve is None:
            raise _BundleRejectError(artifact, f"JWKS key {kid!r} is not EC {_EC_CURVE_NAMES}")
        try:
            x = base64.urlsafe_b64decode(jwk["x"] + "=" * (-len(jwk["x"]) % 4))
            y = base64.urlsafe_b64decode(jwk["y"] + "=" * (-len(jwk["y"]) % 4))
            numbers = self._ec.EllipticCurvePublicNumbers(
                x=int.from_bytes(x, "big"), y=int.from_bytes(y, "big"), curve=curve
            )
            return numbers.public_key()
        except (KeyError, TypeError, ValueError) as exc:
            raise _BundleRejectError(artifact, f"JWKS key {kid!r} is malformed ({exc})") from None


def _bundle_dsse_payload(
    envelope: Any, payload_type: str, keyring: _PublicKeyRing, artifact: str
) -> dict[str, Any]:
    """Verify a single-signature DSSE envelope and return its payload object.

    The signature is checked over the payload bytes exactly as shipped (no
    re-canonicalization), and the payload is parsed only after it verifies.
    """
    from cryptography.exceptions import InvalidSignature

    if not isinstance(envelope, dict):
        raise _BundleRejectError(artifact, "envelope is not a JSON object")
    if envelope.get("payloadType") != payload_type:
        raise _BundleRejectError(
            artifact, f"payloadType {envelope.get('payloadType')!r}, expected {payload_type!r}"
        )
    signatures = envelope.get("signatures")
    if not isinstance(signatures, list) or len(signatures) != 1:
        raise _BundleRejectError(artifact, "expected exactly one signature")
    sig_entry = signatures[0] if isinstance(signatures[0], dict) else {}
    try:
        payload_bytes = base64.b64decode(envelope.get("payload") or "", validate=True)
        signature_der = base64.b64decode(sig_entry.get("sig") or "", validate=True)
    except (TypeError, ValueError):
        raise _BundleRejectError(artifact, "payload or signature is not valid base64") from None
    public_key = keyring.resolve(sig_entry.get("keyid"), artifact)
    try:
        public_key.verify(
            signature_der,
            _dsse_pae(payload_type, payload_bytes),
            _ecdsa_algorithm(public_key),
        )
    except (InvalidSignature, ValueError):
        raise _BundleRejectError(artifact, "signature does not verify") from None
    try:
        payload = json.loads(payload_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _BundleRejectError(artifact, "signed payload is not valid JSON") from None
    if not isinstance(payload, dict):
        raise _BundleRejectError(artifact, "signed payload is not a JSON object")
    return payload


def _bundle_checkpoint(
    entry: Any, keyring: _PublicKeyRing, org_id: Any, artifact: str
) -> tuple[str, dict[str, Any]]:
    """Spec section 7.1 step 4 for one checkpoint entry; returns (root, signed payload)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("merkle_root"), str):
        raise _BundleRejectError(artifact, "checkpoint entry has no merkle_root")
    root = entry["merkle_root"]
    payload = _bundle_dsse_payload(
        entry.get("envelope"), CHECKPOINT_PAYLOAD_TYPE, keyring, artifact
    )
    if payload.get("schema_version") != 1:
        raise _BundleRejectError(
            artifact,
            f"checkpoint {root[:16]} has schema_version {payload.get('schema_version')!r}, "
            "this verifier understands 1",
        )
    if payload.get("merkle_root") != root:
        raise _BundleRejectError(
            artifact, f"checkpoint {root[:16]}: signed root differs from entry"
        )
    if org_id is not None and str(payload.get("org_id")) != str(org_id):
        raise _BundleRejectError(
            artifact, f"checkpoint {root[:16]} is for org {payload.get('org_id')!r}, not {org_id!r}"
        )
    for field in ("tree_size", "first_audit_id", "last_audit_id"):
        if not isinstance(payload.get(field), int):
            raise _BundleRejectError(artifact, f"checkpoint {root[:16]}: signed {field} missing")
    return root, payload


def _bundle_manifest(files: dict[str, bytes], keyring: _PublicKeyRing) -> dict[str, Any]:
    """Spec section 7.1 step 2: signature, versions, and the exact file inventory."""
    envelope = _bundle_json(files, MANIFEST_PATH)
    manifest = _bundle_dsse_payload(envelope, MANIFEST_PAYLOAD_TYPE, keyring, MANIFEST_PATH)
    if manifest.get("schema_version") != 1:
        raise _BundleRejectError(
            MANIFEST_PATH,
            f"schema_version {manifest.get('schema_version')!r}, this verifier understands 1",
        )
    bundle_format = manifest.get("format")
    if not isinstance(bundle_format, str) or bundle_format not in BUNDLE_FORMATS:
        understood = " and ".join(repr(name) for name in BUNDLE_FORMATS)
        raise _BundleRejectError(
            MANIFEST_PATH, f"format {bundle_format!r}, this verifier understands {understood}"
        )
    # The format is only known once the manifest verifies, so its own key is
    # checked against it here; every later signature is checked on resolve.
    keyring.require_format(bundle_format)
    keyring.resolve(envelope["signatures"][0].get("keyid"), MANIFEST_PATH)

    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise _BundleRejectError(MANIFEST_PATH, "files is not a list")
    inventory: dict[str, dict[str, Any]] = {}
    for item in entries:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(k), str) for k in ("path", "sha256", "role")
        ):
            raise _BundleRejectError(
                MANIFEST_PATH, "files[] entries need string path, sha256, role"
            )
        if item["path"] in inventory or item["path"] == MANIFEST_PATH:
            raise _BundleRejectError(
                MANIFEST_PATH, f"files[] lists {item['path']!r} twice or itself"
            )
        inventory[item["path"]] = item
    present = set(files) - {MANIFEST_PATH}
    unlisted = sorted(present - set(inventory))
    if unlisted:
        raise _BundleRejectError(
            "container", f"{unlisted[0]} is not in the signed manifest inventory"
        )
    missing = sorted(set(inventory) - present)
    if missing:
        raise _BundleRejectError("container", f"{missing[0]} is listed in the manifest but missing")
    for path in sorted(inventory):
        if hashlib.sha256(files[path]).hexdigest() != inventory[path]["sha256"]:
            raise _BundleRejectError(path, "SHA-256 does not match the signed manifest")

    by_role: dict[str, list[str]] = {}
    for path, item in inventory.items():
        by_role.setdefault(item["role"], []).append(path)
    for role in ("report", "verifier"):
        if len(by_role.get(role, [])) != 1:
            raise _BundleRejectError(MANIFEST_PATH, f"expected exactly one file with role {role!r}")
    if not _is_case_file_name(by_role["report"][0]):
        raise _BundleRejectError(MANIFEST_PATH, "the report is not a top-level case-file-*.json")
    for role, fixed in _BUNDLE_ROLE_PATHS.items():
        if by_role.get(role, [fixed]) != [fixed]:
            raise _BundleRejectError(
                MANIFEST_PATH, f"role {role!r} must be the single file {fixed}"
            )
    if ("checkpoints" in by_role) != ("proofs" in by_role):
        raise _BundleRejectError(
            MANIFEST_PATH, "evidence-anchor/ needs both checkpoints and proofs"
        )

    counts = manifest.get("counts")
    if not isinstance(counts, dict) or not all(
        isinstance(counts.get(k), int) and counts[k] >= 0
        for k in ("events", "anchored", "pending", "tombstoned")
    ):
        raise _BundleRejectError(
            MANIFEST_PATH, "counts needs non-negative events/anchored/pending/tombstoned"
        )
    if not isinstance(manifest.get("scope"), dict) or not isinstance(manifest.get("org_id"), str):
        raise _BundleRejectError(MANIFEST_PATH, "scope or org_id missing")
    manifest["_by_role"] = {role: paths[0] for role, paths in by_role.items()}
    return manifest


def _bundle_bind(files: dict[str, bytes], keyring: _PublicKeyRing) -> dict[str, Any]:
    """Spec section 7.1 steps 1 to 3: find the artifacts and bind them to the manifest.

    A bundle without manifest.json is pre-v1 (section 8.2): its artifacts are
    located by the fixed layout, and nothing binds them.
    """
    manifest: dict[str, Any] | None = None
    if MANIFEST_PATH in files:
        manifest = _bundle_manifest(files, keyring)
        roles = manifest["_by_role"]
    else:
        reports = sorted(p for p in files if _is_case_file_name(p))
        if len(reports) != 1:
            raise _BundleRejectError(
                "container", f"expected one case-file-*.json, found {len(reports)}"
            )
        roles = {role: p for role, p in _BUNDLE_ROLE_PATHS.items() if p in files}
        roles["report"] = reports[0]
        if ("checkpoints" in roles) != ("proofs" in roles):
            raise _BundleRejectError(
                "container", "evidence-anchor/ needs both checkpoints and proofs"
            )

    report_path = roles["report"]
    report = _bundle_json(files, report_path)
    if not isinstance(report, dict):
        raise _BundleRejectError(report_path, "not a JSON object")
    events = report.get("events")
    if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
        raise _BundleRejectError(report_path, "events is not a list of objects")
    ids = [e.get("id") for e in events]
    if not all(isinstance(i, int) for i in ids) or len(set(ids)) != len(ids):
        raise _BundleRejectError(report_path, "event ids must be unique integers")

    scope = report.get("scope")
    if manifest is None and scope is None:
        scope = {"type": "org"}  # pre-scope exports: the 1.5.0 `chain` rule
    if not isinstance(scope, dict):
        raise _BundleRejectError(report_path, "scope is missing")
    if scope.get("type") not in BUNDLE_SCOPES:
        raise _BundleRejectError(report_path, f"unknown scope type {scope.get('type')!r}")

    org_id = scope.get("org_id")
    if manifest is not None:
        org_id = manifest["org_id"]
        if scope != manifest["scope"]:
            raise _BundleRejectError(report_path, "scope does not match the signed manifest")
        if report.get("org_id", org_id) != org_id or scope.get("org_id", org_id) != org_id:
            raise _BundleRejectError(report_path, "org_id does not match the signed manifest")
        if manifest["counts"]["events"] != len(events):
            raise _BundleRejectError(
                report_path,
                f"{len(events)} events, the signed manifest says {manifest['counts']['events']}",
            )
        expected_range = {"first_audit_id": min(ids), "last_audit_id": max(ids)} if ids else None
        if manifest.get("range") != expected_range:
            raise _BundleRejectError(
                report_path, "event id range does not match the signed manifest"
            )

    return {
        "files": files,
        "manifest": manifest,
        "roles": roles,
        "report_path": report_path,
        "report": report,
        "events": events,
        "scope": scope,
        "org_id": org_id,
        "witness": {},  # root -> held envelope and signed_at, for Tier W
    }


def _bundle_anchor(ctx: dict[str, Any], keyring: _PublicKeyRing) -> tuple[int, int]:
    """Spec section 7.1 steps 4 and 5; returns (anchored, pending)."""
    files, roles, manifest = ctx["files"], ctx["roles"], ctx["manifest"]
    events_by_id = {e["id"]: e for e in ctx["events"]}

    if "checkpoints" not in roles:
        if manifest is not None and (
            manifest["counts"]["anchored"] != 0
            or manifest["counts"]["pending"] != len(events_by_id)
        ):
            raise _BundleRejectError(
                MANIFEST_PATH, "counts claim anchored events but no evidence-anchor/"
            )
        return 0, len(events_by_id)

    cp_path, proofs_path = roles["checkpoints"], roles["proofs"]
    checkpoints = _bundle_json(files, cp_path)
    if not isinstance(checkpoints, list):
        raise _BundleRejectError(cp_path, "not a JSON array")
    signed: dict[str, dict[str, Any]] = {}
    for entry in checkpoints:
        root, payload = _bundle_checkpoint(entry, keyring, ctx["org_id"], cp_path)
        signed[root] = payload
        ctx["witness"][root] = {
            "envelope": entry["envelope"],
            "signed_at": payload.get("signed_at"),
        }

    doc = _bundle_json(files, proofs_path)
    proofs = doc.get("proofs") if isinstance(doc, dict) else None
    pending = doc.get("pending") if isinstance(doc, dict) else None
    if not isinstance(proofs, list) or not isinstance(pending, list):
        raise _BundleRejectError(proofs_path, "expected an object with proofs and pending lists")

    for proof in proofs:
        if not isinstance(proof, dict) or not all(
            isinstance(proof.get(k), int) for k in ("audit_id", "index", "tree_size")
        ):
            raise _BundleRejectError(proofs_path, "proof needs integer audit_id, index, tree_size")
        audit_id = proof["audit_id"]
        label = f"proof for event {audit_id}"
        root = proof.get("merkle_root")
        payload = signed.get(root) if isinstance(root, str) else None
        if payload is None:
            raise _BundleRejectError(proofs_path, f"{label} cites a root no checkpoint signed")
        if proof["tree_size"] != payload["tree_size"]:
            raise _BundleRejectError(proofs_path, f"{label}: tree_size differs from the signed one")
        if not payload["first_audit_id"] <= audit_id <= payload["last_audit_id"]:
            raise _BundleRejectError(
                proofs_path, f"{label}: outside the checkpoint's signed id range"
            )
        leaf = _hex_bytes(proof.get("entry_hash"), proofs_path, f"{label} entry_hash")
        path = proof.get("proof")
        if not isinstance(path, list):
            raise _BundleRejectError(proofs_path, f"{label}: proof is not a list")
        siblings = [_hex_bytes(h, proofs_path, f"{label} proof hash") for h in path]
        root_bytes = _hex_bytes(root, proofs_path, f"{label} merkle_root")
        if not _merkle_verify_inclusion(
            leaf, proof["index"], proof["tree_size"], siblings, root_bytes
        ):
            raise _BundleRejectError(
                proofs_path, f"{label}: audit path does not reach the signed root"
            )
        event = events_by_id.get(audit_id)
        if event is None:
            raise _BundleRejectError(proofs_path, f"{label}: no exported event has that id")
        if event.get("entry_hash") != proof["entry_hash"]:
            raise _BundleRejectError(
                ctx["report_path"], f"event {audit_id}: entry_hash is not the anchored one"
            )

    accounted = [p["audit_id"] for p in proofs] + list(pending)
    if len(set(accounted)) != len(accounted):
        raise _BundleRejectError(
            proofs_path, "an event id appears more than once in proofs and pending"
        )
    if set(accounted) != set(events_by_id):
        missing = sorted(set(events_by_id) - set(accounted), key=str)
        extra = sorted(set(accounted) - set(events_by_id), key=str)
        detail = f"unaccounted events {missing[:5]}" if missing else f"unknown ids {extra[:5]}"
        raise _BundleRejectError(
            proofs_path, f"proofs and pending do not cover the export: {detail}"
        )
    if manifest is not None and (
        manifest["counts"]["anchored"] != len(proofs)
        or manifest["counts"]["pending"] != len(pending)
    ):
        raise _BundleRejectError(
            MANIFEST_PATH, "anchored/pending counts do not match the proofs file"
        )
    return len(proofs), len(pending)


def _bundle_load_tombstones(ctx: dict[str, Any]) -> dict[str, Any] | None:
    files, roles, manifest = ctx["files"], ctx["roles"], ctx["manifest"]
    if "tombstones" not in roles:
        if manifest is not None and manifest["counts"]["tombstoned"] != 0:
            raise _BundleRejectError(
                MANIFEST_PATH, "counts claim tombstones but no retention/ folder"
            )
        return None
    path = roles["tombstones"]
    doc = _bundle_json(files, path)
    if not isinstance(doc, dict) or doc.get("format") != TOMBSTONES_FORMAT:
        raise _BundleRejectError(path, f"not a {TOMBSTONES_FORMAT} document")
    tombstones = doc.get("tombstones")
    if not isinstance(tombstones, list) or not all(isinstance(t, dict) for t in tombstones):
        raise _BundleRejectError(path, "tombstones is not a list of objects")
    if ctx["org_id"] is not None and str(doc.get("org_id")) != str(ctx["org_id"]):
        raise _BundleRejectError(
            path, f"file is for org {doc.get('org_id')!r}, not {ctx['org_id']!r}"
        )
    if manifest is not None:
        if doc.get("range") != manifest.get("range"):
            raise _BundleRejectError(path, "range does not match the signed manifest")
        if len(tombstones) != manifest["counts"]["tombstoned"]:
            raise _BundleRejectError(path, "tombstone count does not match the signed manifest")
    by_seq: dict[int, dict[str, Any]] = {}
    for tomb in tombstones:
        seq = tomb.get("org_chain_seq")
        if not isinstance(seq, int) or seq in by_seq:
            raise _BundleRejectError(path, "tombstone org_chain_seq values must be unique integers")
        by_seq[seq] = tomb
    return {
        "path": path,
        "by_seq": by_seq,
        "count": len(tombstones),
        "checkpoints": {
            c.get("merkle_root"): c for c in doc.get("checkpoints") or [] if isinstance(c, dict)
        },
        "receipts": {r.get("id"): r for r in doc.get("receipts") or [] if isinstance(r, dict)},
        "signed": {},
    }


def _bundle_account_gap(
    tombs: dict[str, Any], first_missing: int, next_seq: int, keyring: _PublicKeyRing, org_id: Any
) -> str:
    """Spec section 7.1 step 7 for one gap; returns the last tombstone's entry_hash_org.

    The retention-tombstones algorithm, with the v1 rules: the cited
    checkpoint's signature is mandatory, and the signed tree_size and id
    range must agree with the frozen leaves the tombstone is matched against.
    """
    path = tombs["path"]
    last_org_hash = ""
    for seq in range(first_missing, next_seq):
        tomb = tombs["by_seq"].get(seq)
        if tomb is None:
            raise _BundleRejectError(
                path, f"unaccounted deletion: sequence gap at seq {seq} has no retention tombstone"
            )
        root = tomb.get("merkle_root")
        cp = tombs["checkpoints"].get(root)
        if cp is None:
            raise _BundleRejectError(
                path, f"tombstone for seq {seq} cites a checkpoint the file lacks"
            )
        if root not in tombs["signed"]:
            _, payload = _bundle_checkpoint(cp, keyring, org_id, path)
            leaves = cp.get("leaves")
            ids = cp.get("audit_log_ids")
            if not isinstance(leaves, list) or not isinstance(ids, list) or len(leaves) != len(ids):
                raise _BundleRejectError(
                    path, f"checkpoint {root[:16]}: leaves and ids do not pair up"
                )
            leaf_bytes = [_hex_bytes(h, path, f"checkpoint {root[:16]} leaf") for h in leaves]
            if not leaf_bytes or _merkle_root_over_leaves(leaf_bytes).hex() != root:
                raise _BundleRejectError(
                    path, f"checkpoint {root[:16]}: leaves do not hash to its root"
                )
            if len(leaves) != payload["tree_size"]:
                raise _BundleRejectError(
                    path, f"checkpoint {root[:16]}: leaf count is not signed tree_size"
                )
            tombs["signed"][root] = payload
        payload = tombs["signed"][root]
        audit_id = tomb.get("audit_id")
        if not isinstance(audit_id, int) or not (
            payload["first_audit_id"] <= audit_id <= payload["last_audit_id"]
        ):
            raise _BundleRejectError(
                path, f"tombstone for seq {seq}: row outside the signed id range"
            )
        ids = cp["audit_log_ids"]
        if audit_id not in ids or cp["leaves"][ids.index(audit_id)] != tomb.get("entry_hash"):
            raise _BundleRejectError(
                path, f"tombstone for seq {seq}: entry_hash is not the signed leaf"
            )
        receipt = tombs["receipts"].get(tomb.get("event_id"))
        if (
            receipt is None
            or receipt.get("event_type") != "tombstone"
            or receipt.get("audit_log_id") is None
        ):
            raise _BundleRejectError(
                path, f"tombstone for seq {seq}: receipt missing or not chained"
            )
        org_hash = tomb.get("entry_hash_org")
        if not isinstance(org_hash, str) or not org_hash:
            raise _BundleRejectError(path, f"tombstone for seq {seq} carries no entry_hash_org")
        last_org_hash = org_hash
    return last_org_hash


def _bundle_structure(ctx: dict[str, Any], keyring: _PublicKeyRing) -> tuple[int, bool]:
    """Spec section 7.1 steps 6 and 7 over stored values; returns (tombstoned, checked).

    `checked` is False only for a pre-v1 export that predates the per-org
    chain, where there is no structure to check (a v1 bundle rejects).
    """
    events, report_path = ctx["events"], ctx["report_path"]
    tombs = _bundle_load_tombstones(ctx)
    tombstoned = tombs["count"] if tombs else 0
    if not _entries_have_org_chain(events):
        if ctx["manifest"] is not None and events:
            raise _BundleRejectError(report_path, "events lack the per-org chain fields")
        return tombstoned, False

    ordered = sorted(events, key=lambda e: e["org_chain_seq"])
    seqs = [e["org_chain_seq"] for e in ordered]
    if not all(isinstance(s, int) for s in seqs) or len(set(seqs)) != len(seqs):
        raise _BundleRejectError(report_path, "org_chain_seq values must be unique integers")
    if tombs is not None:
        overlap = sorted(set(tombs["by_seq"]) & set(seqs))
        if overlap:
            raise _BundleRejectError(
                tombs["path"], f"seq {overlap[0]} is both tombstoned and a surviving row"
            )

    completeness = ctx["scope"]["type"] == "org"
    for i in range(1, len(ordered)):
        prev, entry = ordered[i - 1], ordered[i]
        seq, expected_seq = entry["org_chain_seq"], prev["org_chain_seq"] + 1
        expected_prev = prev["entry_hash_org"]
        if seq != expected_seq:
            if not completeness:
                continue  # a sparse slice: other activity owns these seqs
            if tombs is None:
                raise _BundleRejectError(
                    report_path,
                    f"unaccounted deletion: sequence gap at seq {expected_seq} "
                    "and the bundle carries no retention/tombstones.json",
                )
            expected_prev = _bundle_account_gap(tombs, expected_seq, seq, keyring, ctx["org_id"])
        if entry.get("prev_hash_org") != expected_prev:
            raise _BundleRejectError(
                report_path, f"seq {seq}: prev_hash_org does not link to its predecessor"
            )
    for root, payload in (tombs["signed"] if tombs else {}).items():
        ctx["witness"].setdefault(
            root,
            {
                "envelope": tombs["checkpoints"][root]["envelope"],
                "signed_at": payload.get("signed_at"),
            },
        )
    return tombstoned, True


def _bundle_tier_k(ctx: dict[str, Any], keys: list[bytes]) -> dict[str, Any]:
    """Spec section 7.2: recompute the org chain and the report signature."""
    events, report, report_path = ctx["events"], ctx["report"], ctx["report_path"]
    if not _entries_have_org_chain(events):
        return {
            "outcome": "UNAVAILABLE",
            "reason": "export predates the per-org chain; use `chain --global`",
        }
    keymap = {_key_fingerprint(k): k for k in keys}
    verified = not_covered = 0
    for entry in events:
        fp = entry.get("key_fingerprint")
        stored, prev = entry.get("entry_hash_org", ""), entry.get("prev_hash_org", "")
        if fp and fp not in keymap:
            not_covered += 1
            continue
        if fp:
            recomputed = _compute_entry_hash(keymap[fp], entry, prev)
            matched = hmac.compare_digest(recomputed, stored)
        else:
            matched, _ = _entry_hash_matches_any(keys, entry, prev, stored)
        if not matched:
            raise _BundleRejectError(
                report_path,
                f"event {entry.get('id')}: entry_hash_org does not match its content "
                "under the supplied key",
            )
        verified += 1
    if verified == 0:
        return {
            "outcome": "UNAVAILABLE",
            "reason": "no key coverage: no supplied key matches any row's key epoch",
            "entries_verified": 0,
            "entries_not_covered": not_covered,
        }

    cv = report.get("chain_verification", report)
    cv = cv if isinstance(cv, dict) else {}
    chain_valid = cv.get("chain_valid", cv.get("valid"))
    fields = (report.get("report_id"), report.get("generated_at"), report.get("report_signature"))
    if not all(isinstance(f, str) for f in fields) or None in (
        chain_valid,
        cv.get("total_entries"),
        cv.get("entries_verified"),
    ):
        raise _BundleRejectError(report_path, "report signature fields are missing")
    report_id, generated_at, signature = fields
    if not any(
        hmac.compare_digest(
            _compute_report_signature(
                key,
                report_id,
                generated_at,
                chain_valid,
                cv["total_entries"],
                cv["entries_verified"],
            ),
            signature,
        )
        for key in keys
    ):
        raise _BundleRejectError(
            report_path, "report_signature does not verify under the supplied key(s)"
        )
    if cv["total_entries"] != len(events):
        raise _BundleRejectError(
            report_path, f"platform claims {cv['total_entries']} entries, {len(events)} exported"
        )
    if chain_valid is not True:
        raise _BundleRejectError(
            report_path, "the platform's own chain_verification reports invalid"
        )
    return {"outcome": "VERIFIED", "entries_verified": verified, "entries_not_covered": not_covered}


# -- Tier W: the online witness check (spec section 7.3) -------------------
#
# The only network code in this tool, and off unless --online is passed.
# Each checkpoint the bundle relied on is looked up in the public record: the
# live feed first, then the GitHub mirror when the feed cannot answer (the
# disappearance case in spec section 2). A source that cannot answer is
# UNAVAILABLE, never evidence; a source that answers differently is a split
# view and a rejection.

DEFAULT_FEED_URL = "https://api.ai-identity.co"
DEFAULT_MIRROR_URL = (
    "https://raw.githubusercontent.com/Levaj2000/AI-Identity/evidence-anchor-mirror"
)
MIRROR_INTERVAL_SECONDS = 6 * 3600  # evidence-anchor-mirror.yml runs every 6 hours
WITNESS_TIMEOUT_SECONDS = 15
_SPLIT_VIEW_ADVICE = "report to security@ai-identity.co and keep the bundle"


class _WitnessUnreachableError(Exception):
    """The source gave no usable answer; that is not evidence either way."""


def _witness_get(url: str) -> tuple[int, bytes]:
    """GET ``url``; (status, body) for any HTTP answer, else _WitnessUnreachableError."""
    import http.client
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=WITNESS_TIMEOUT_SECONDS) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise _WitnessUnreachableError(str(getattr(exc, "reason", exc))) from None


def _parse_rfc3339(value: Any) -> datetime | None:
    """Parse a feed or mirror timestamp; None when it cannot be dated."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


class _WitnessMirror:
    """The mirror branch's checkpoints.ndjson and mirror-state.json, fetched once."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.entries: dict[str, Any] | None = None
        self.mirrored_at: datetime | None = None
        self.error = ""
        self._loaded = False

    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            status, body = _witness_get(f"{self.base_url}/checkpoints.ndjson")
            if status != 200:
                raise _WitnessUnreachableError(f"HTTP {status}")
            entries: dict[str, Any] = {}
            for line in body.decode("utf-8").splitlines():
                entry = json.loads(line) if line.strip() else None
                if isinstance(entry, dict) and isinstance(entry.get("merkle_root"), str):
                    entries[entry["merkle_root"]] = entry
        except (_WitnessUnreachableError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.error = str(exc) or type(exc).__name__
            return
        self.entries = entries
        try:
            status, body = _witness_get(f"{self.base_url}/mirror-state.json")
            state = json.loads(body) if status == 200 else None
        except (_WitnessUnreachableError, UnicodeDecodeError, json.JSONDecodeError):
            state = None
        if isinstance(state, dict):
            self.mirrored_at = _parse_rfc3339(state.get("mirrored_at"))


def _witness_root(
    root: str, held: dict[str, Any], feed_url: str, mirror: _WitnessMirror
) -> dict[str, Any]:
    """Look one verified checkpoint up in the public record.

    Returns {merkle_root, result, source|detail} with result WITNESSED,
    NOT YET WITNESSED or UNAVAILABLE; raises _BundleRejectError on a split view.
    """
    import urllib.parse

    short = root[:16]
    url = f"{feed_url.rstrip('/')}/evidence-anchor/checkpoints/{urllib.parse.quote(root, safe='')}"
    try:
        status, body = _witness_get(url)
        feed_note = f"feed answered HTTP {status}"
    except _WitnessUnreachableError as exc:
        status, body, feed_note = None, b"", f"feed unreachable ({exc})"
    if status == 404:
        raise _BundleRejectError(
            "witness",
            f"split view: the public feed has no checkpoint {short}, which verifies "
            f"offline; {_SPLIT_VIEW_ADVICE}",
        )
    if status == 200:
        try:
            served = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            served = None
        if isinstance(served, dict) and "envelope" in served:
            if served.get("merkle_root") == root and served["envelope"] == held["envelope"]:
                return {"merkle_root": root, "result": "WITNESSED", "source": "feed"}
            raise _BundleRejectError(
                "witness",
                f"split view: the public feed serves a different envelope for checkpoint "
                f"{short}; {_SPLIT_VIEW_ADVICE}",
            )
        feed_note = "feed answered HTTP 200 with an unreadable body"

    mirror.load()
    if mirror.entries is None:
        detail = f"{feed_note}; mirror unreachable ({mirror.error})"
        return {"merkle_root": root, "result": "UNAVAILABLE", "detail": detail}
    entry = mirror.entries.get(root)
    if entry is not None:
        if entry.get("envelope") == held["envelope"]:
            return {"merkle_root": root, "result": "WITNESSED", "source": "mirror"}
        raise _BundleRejectError(
            "witness",
            f"split view: the public mirror holds a different envelope for checkpoint "
            f"{short}; {_SPLIT_VIEW_ADVICE}",
        )
    signed_at = _parse_rfc3339(held.get("signed_at"))
    if signed_at is None or mirror.mirrored_at is None:
        detail = f"{feed_note}; mirror lacks it and the snapshot cannot be dated against it"
        return {"merkle_root": root, "result": "UNAVAILABLE", "detail": detail}
    horizon = mirror.mirrored_at.timestamp() - MIRROR_INTERVAL_SECONDS
    if signed_at.timestamp() > horizon:
        detail = f"{feed_note}; signed too recently for the mirror snapshot to hold it"
        return {"merkle_root": root, "result": "NOT YET WITNESSED", "detail": detail}
    raise _BundleRejectError(
        "witness",
        f"split view: checkpoint {short} was signed at {held.get('signed_at')}, more than "
        f"one mirror interval before the mirror snapshot of {mirror.mirrored_at.isoformat()}, "
        f"which does not hold it; {_SPLIT_VIEW_ADVICE}",
    )


def _bundle_tier_w(ctx: dict[str, Any], feed_url: str, mirror_url: str) -> dict[str, Any]:
    """Spec section 7.3 over every checkpoint Tier P verified, anchor and tombstone alike."""
    roots = ctx.get("witness") or {}
    if not roots:
        return {"outcome": "UNAVAILABLE", "reason": "no verified checkpoints to witness"}
    mirror = _WitnessMirror(mirror_url)
    results = [_witness_root(root, held, feed_url, mirror) for root, held in sorted(roots.items())]
    witnessed = [r for r in results if r["result"] == "WITNESSED"]
    tier: dict[str, Any] = {
        "checkpoints": results,
        "witnessed": len(witnessed),
        "via_feed": sum(1 for r in witnessed if r["source"] == "feed"),
        "via_mirror": sum(1 for r in witnessed if r["source"] == "mirror"),
        "total": len(results),
    }
    if len(witnessed) == len(results):
        tier["outcome"] = "VERIFIED"
        return tier
    not_yet = sum(1 for r in results if r["result"] == "NOT YET WITNESSED")
    unreachable = len(results) - len(witnessed) - not_yet
    tier["outcome"] = "UNAVAILABLE"
    tier["reason"] = (
        f"{len(witnessed)} of {len(results)} checkpoints witnessed; {not_yet} not yet in "
        f"the mirror, {unreachable} with no reachable source (re-check later)"
    )
    return tier


def _bundle_rejected(exc: _BundleRejectError) -> dict[str, Any]:
    return {"outcome": "REJECTED", "artifact": exc.artifact, "reason": exc.reason}


def _print_bundle_result(path: str, ctx: dict[str, Any] | None, tiers: dict[str, Any]) -> None:
    colour = {"VERIFIED": _green, "REJECTED": _red}
    print()
    print(_bold("AI Identity - Case File Bundle Verification"))
    print("=" * 43)
    print(f"  Bundle:   {os.path.basename(os.path.normpath(path))}")
    if ctx is not None:
        if ctx["manifest"] is not None:
            print(f"  Format:   {ctx['manifest']['format']} (manifest signature valid)")
        else:
            print("  Format:   pre-v1 (no manifest.json: bundle integrity unsigned)")
        scope = ctx["scope"]["type"]
        claim = "completeness claimed" if scope == "org" else "slice, no completeness claim"
        print(f"  Scope:    {scope} ({claim})")
    print()
    for name in ("P", "K", "W"):
        tier = tiers[name]
        outcome = tier["outcome"]
        if outcome == "REJECTED":
            detail = f"{tier['artifact']}: {tier['reason']}"
        elif name == "P" and "anchored" in tier:
            detail = (
                f"{tier['anchored']} anchored, {tier['pending']} pending, "
                f"{tier['tombstoned']} tombstoned"
            )
            if not tier.get("structure_checked", True):
                detail += " (no per-org chain: structure not checked)"
        elif name == "W" and outcome == "VERIFIED":
            detail = (
                f"{tier['witnessed']} checkpoint(s) in the public record "
                f"({tier['via_feed']} feed, {tier['via_mirror']} mirror)"
            )
        elif name == "K" and outcome == "VERIFIED":
            total = tier["entries_verified"] + tier["entries_not_covered"]
            detail = f"{tier['entries_verified']}/{total} rows under supplied keys"
            if tier["entries_not_covered"]:
                detail += f" ({tier['entries_not_covered']} from key epochs not supplied)"
        else:
            detail = tier.get("reason", "")
        label = colour.get(outcome, lambda s: s)(f"{outcome:<11}")
        print(f"  Tier {name}:   {label}  {detail}")
    print()


def cmd_bundle(args: argparse.Namespace) -> int:
    """Verify a whole Case File bundle, reporting Tiers P, K and W separately."""
    _require_cryptography("bundle")
    if not args.pubkey and not args.jwks:
        print(
            "Error: Provide the signer public key via --jwks <jwks.json> or --pubkey <pem-file>;\n"
            "Tier P verifies the manifest and checkpoint signatures with it.",
            file=sys.stderr,
        )
        return 2
    for url in (args.feed_url, args.mirror_url):
        if not url.startswith(("https://", "http://")):
            print(f"Error: {url!r} is not an http(s) URL.", file=sys.stderr)
            return 2
    keyring = _PublicKeyRing(args)

    tiers: dict[str, Any] = {
        "P": {"outcome": "REJECTED"},
        "K": {"outcome": "UNAVAILABLE"},
        "W": {"outcome": "UNAVAILABLE", "reason": "not run: offline (pass --online to check)"},
    }
    ctx: dict[str, Any] | None = None
    try:
        ctx = _bundle_bind(_read_bundle(args.path), keyring)
    except _BundleRejectError as exc:
        tiers["P"] = _bundle_rejected(exc)
        tiers["K"]["reason"] = "not run: the bundle failed Tier P before it could be bound"

    if ctx is not None:
        try:
            anchored, pending = _bundle_anchor(ctx, keyring)
            tombstoned, structure_checked = _bundle_structure(ctx, keyring)
            tiers["P"] = {
                "outcome": "VERIFIED" if ctx["manifest"] is not None else "PRE-V1",
                "events": len(ctx["events"]),
                "anchored": anchored,
                "pending": pending,
                "tombstoned": tombstoned,
                "structure_checked": structure_checked,
                "completeness_claimed": ctx["scope"]["type"] == "org",
            }
        except _BundleRejectError as exc:
            tiers["P"] = _bundle_rejected(exc)

        keys: list[bytes] = []
        for raw in [os.environ.get("AI_IDENTITY_HMAC_KEY")] + list(args.extra_keys or []):
            if raw and raw.encode("utf-8") not in keys:
                keys.append(raw.encode("utf-8"))
        if not keys:
            tiers["K"]["reason"] = "no key supplied (set AI_IDENTITY_HMAC_KEY or pass --key)"
        else:
            try:
                tiers["K"] = _bundle_tier_k(ctx, keys)
            except _BundleRejectError as exc:
                tiers["K"] = _bundle_rejected(exc)

    if args.online and (ctx is None or tiers["P"]["outcome"] == "REJECTED"):
        tiers["W"]["reason"] = "not run: Tier P did not verify the checkpoints"
    elif args.online:
        try:
            tiers["W"] = _bundle_tier_w(ctx, args.feed_url, args.mirror_url)
        except _BundleRejectError as exc:
            tiers["W"] = _bundle_rejected(exc)

    outcomes = [tier["outcome"] for tier in tiers.values()]
    if "REJECTED" in outcomes:
        result, code = "rejected", 1
    elif tiers["P"]["outcome"] == "VERIFIED":
        result, code = "verified", 0
    else:
        result, code = "pre_v1", EXIT_NOT_VERIFIED

    if args.json:
        print(
            json.dumps(
                {
                    "tool": TOOL_NAME,
                    "version": __version__,
                    "command": "bundle",
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "result": result,
                    "format": ctx["manifest"]["format"] if ctx and ctx["manifest"] else None,
                    "scope": ctx["scope"] if ctx else None,
                    "tiers": tiers,
                },
                indent=2,
            )
        )
    else:
        _print_bundle_result(args.path, ctx, tiers)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai_identity_verify",
        description=(
            "AI Identity \u2014 Offline Verification CLI\n"
            "Verify chain-of-custody certificates and HMAC audit chains\n"
            "from AI Identity forensic exports, completely offline."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  %(prog)s report forensics_report.json\n"
            "  %(prog)s chain audit_export.json --verbose\n"
            "  %(prog)s chain audit_export.json --json\n"
            "  %(prog)s chain audit_export.json --key <retired-key>   # multi key-epoch\n"
            "  %(prog)s chain case-file.json --tombstones retention/tombstones.json "
            "--jwks keys.json\n"
            "  %(prog)s attestation envelope.json --pubkey signer.pem\n"
            "  %(prog)s attestation envelope.json --jwks keys.json\n"
            "  %(prog)s bundle ai-identity-case-file-*.zip --jwks keys.json\n"
            "\n"
            "Environment:\n"
            "  AI_IDENTITY_HMAC_KEY  HMAC secret key (required for report/chain;\n"
            "                        optional for bundle, where it enables Tier K)\n"
            "\n"
            "Exit codes:\n"
            "  0  Verification passed\n"
            "  1  Verification failed (invalid signature or broken chain)\n"
            "  2  Usage error (missing file, bad JSON, missing env var)\n"
            "  3  bundle only: nothing rejected, but Tier P is not VERIFIED (pre-v1)\n"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    # Common flags
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show detailed output for each verification step",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON (for CI/automation)",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable colored output",
    )

    subparsers = parser.add_subparsers(dest="command", help="Verification command")

    # report subcommand
    report_parser = subparsers.add_parser(
        "report",
        help="Verify chain-of-custody certificate on an exported report",
        description="Verify the HMAC-SHA256 signature on an AI Identity forensics report.",
    )
    report_parser.add_argument(
        "file",
        help="Path to a JSON report file (ForensicsReportResponse)",
    )
    report_parser.add_argument(
        "--key",
        dest="extra_keys",
        action="append",
        metavar="KEY",
        help=(
            "Additional HMAC key to try (repeatable), e.g. a retired key from "
            "before a key regeneration. AI_IDENTITY_HMAC_KEY remains the primary."
        ),
    )

    # attestation subcommand
    attestation_parser = subparsers.add_parser(
        "attestation",
        help="Verify a forensic attestation DSSE envelope",
        description=(
            "Verify the ECDSA signature on an AI Identity forensic "
            "attestation envelope (DSSE + JCS). Requires the `cryptography` "
            "package (the `report` and `chain` commands do not)."
        ),
    )
    attestation_parser.add_argument(
        "file",
        help=(
            "Path to a JSON file containing either a bare DSSE envelope or the "
            "full response of GET /api/v1/sessions/{id}/attestation (the "
            "envelope is unwrapped from its `envelope` field automatically)"
        ),
    )
    attestation_parser.add_argument(
        "--pubkey",
        metavar="PEM",
        help=(
            "Path to a PEM-encoded ECDSA public key (P-256 or P-384). Use when you've "
            "pinned a specific verification key. Mutually exclusive with --jwks."
        ),
    )
    attestation_parser.add_argument(
        "--jwks",
        metavar="JSON",
        help=(
            "Path to a JWKS file (as served by "
            "/.well-known/ai-identity-public-keys.json). The envelope's "
            "keyid is matched against the JWKS to pick the right public key. "
            "Mutually exclusive with --pubkey."
        ),
    )

    # inclusion-proof subcommand (Evidence Anchor)
    incl_parser = subparsers.add_parser(
        "inclusion-proof",
        help="Verify Merkle inclusion proofs against signed checkpoints",
        description=(
            "Verify that exported audit events are committed to a signed "
            "Merkle checkpoint, using only the public key — no shared secret. "
            "Reads the evidence-anchor/ files from a Case File bundle. Requires "
            "the `cryptography` package."
        ),
    )
    incl_parser.add_argument(
        "--checkpoints",
        metavar="JSON",
        required=True,
        help="Path to evidence-anchor/checkpoints.json",
    )
    incl_parser.add_argument(
        "--proofs",
        metavar="JSON",
        required=True,
        help="Path to evidence-anchor/inclusion-proofs.json",
    )
    incl_parser.add_argument(
        "--pubkey",
        metavar="PEM",
        help="Path to a PEM-encoded ECDSA public key (P-256 or P-384). Mutually exclusive with --jwks.",
    )
    incl_parser.add_argument(
        "--jwks",
        metavar="JSON",
        help=(
            "Path to a JWKS file (/.well-known/ai-identity-public-keys.json). "
            "The checkpoint keyid is matched against it. Mutually exclusive with --pubkey."
        ),
    )

    # bundle subcommand (Case File bundle format v1)
    bundle_parser = subparsers.add_parser(
        "bundle",
        help="Verify a whole Case File bundle (ZIP or extracted directory), tier by tier",
        description=(
            "Verify an AI Identity Case File bundle per "
            "docs/forensics/export-bundle-format.md and report each tier separately: "
            "Tier P (public: manifest signature, checkpoints, inclusion proofs, org-slice "
            "structure, tombstones) needs only --jwks or --pubkey; Tier K (key-holder: "
            "per-row HMAC and report signature) runs when AI_IDENTITY_HMAC_KEY or --key "
            "is supplied; Tier W (the checkpoints appear, identical, in the public feed or "
            "its mirror) runs only with --online. Requires the `cryptography` package."
        ),
    )
    bundle_parser.add_argument(
        "path",
        help="Path to the Case File ZIP, or to the directory it was extracted into",
    )
    bundle_parser.add_argument(
        "--jwks",
        metavar="JSON",
        help=(
            "Path to a JWKS file (/.well-known/ai-identity-public-keys.json, or a copy "
            "saved with the bundle). Envelope keyids are matched against it. "
            "Mutually exclusive with --pubkey."
        ),
    )
    bundle_parser.add_argument(
        "--pubkey",
        metavar="PEM",
        help="Path to a pinned PEM ECDSA public key (P-256 or P-384). Mutually exclusive with --jwks.",
    )
    bundle_parser.add_argument(
        "--key",
        dest="extra_keys",
        action="append",
        metavar="KEY",
        help=(
            "HMAC key for Tier K (repeatable), in addition to AI_IDENTITY_HMAC_KEY: "
            "retired epoch keys go here. Without any key, Tier K is UNAVAILABLE."
        ),
    )
    bundle_parser.add_argument(
        "--online",
        action="store_true",
        help=(
            "Run Tier W: look each verified checkpoint up in the public feed, falling back "
            "to the GitHub mirror when the feed cannot answer. The only network access "
            "this tool makes; off by default."
        ),
    )
    bundle_parser.add_argument(
        "--feed-url",
        metavar="URL",
        default=DEFAULT_FEED_URL,
        help=f"Base URL of the public checkpoint feed (default {DEFAULT_FEED_URL}).",
    )
    bundle_parser.add_argument(
        "--mirror-url",
        metavar="URL",
        default=DEFAULT_MIRROR_URL,
        help=(
            "Base URL of a mirror holding checkpoints.ndjson and mirror-state.json "
            "(default: the evidence-anchor-mirror branch of this repository)."
        ),
    )

    # chain subcommand
    chain_parser = subparsers.add_parser(
        "chain",
        help="Verify the full HMAC audit chain from an exported audit log",
        description="Walk the sequential HMAC chain and verify each entry's integrity.",
    )
    chain_parser.add_argument(
        "file",
        help="Path to a JSON file containing audit log entries",
    )
    chain_parser.add_argument(
        "--key",
        dest="extra_keys",
        action="append",
        metavar="KEY",
        help=(
            "Additional HMAC key to try (repeatable). An org's history can span "
            "key epochs — rows written before your key existed, or before a key "
            "regeneration, verify only with that epoch's key. Supply every key "
            "you hold to cover all epochs; entries from epochs you don't hold "
            "are reported as 'not covered', never as tampering."
        ),
    )
    chain_parser.add_argument(
        "--expected-prev-hash",
        metavar="HEX",
        default=None,
        help=(
            "Expected prev_hash of the first entry in a partial export. "
            "Anchors the export to a known position in the full chain, "
            "proving no entries were prepended or the start-point was not altered. "
            "Obtain this value from the entry immediately before your export window."
        ),
    )
    chain_parser.add_argument(
        "--tombstones",
        metavar="JSON",
        default=None,
        help=(
            "Path to retention/tombstones.json from the Case File bundle. A sequence "
            "gap in an org-scope export is then accounted for by retention "
            "tombstones: every missing sequence needs a tombstone whose entry_hash "
            "is the leaf of the cited signed checkpoint, whose receipt is chained, "
            "and whose entry_hash_org links the next surviving row. Without this "
            "flag a gap is a failure, as before."
        ),
    )
    chain_parser.add_argument(
        "--pubkey",
        metavar="PEM",
        help=(
            "With --tombstones: PEM public key used to verify the signatures of the "
            "checkpoints the tombstones cite. Mutually exclusive with --jwks."
        ),
    )
    chain_parser.add_argument(
        "--jwks",
        metavar="JSON",
        help=(
            "With --tombstones: JWKS file (/.well-known/ai-identity-public-keys.json) "
            "used to verify the cited checkpoints' signatures. Mutually exclusive "
            "with --pubkey. Needs the `cryptography` package."
        ),
    )
    chain_parser.add_argument(
        "--global",
        dest="global_chain",
        action="store_true",
        help=(
            "Force verification against the legacy platform-wide chain "
            "(prev_hash/entry_hash) instead of the per-org chain. By default, "
            "exports that carry per-org chain fields are verified per-org, "
            "which gives a tenant-scoped completeness proof (no gaps in "
            "this org's sequence). Use --global to verify older reports "
            "exported before the per-org chain migration."
        ),
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    global _NO_COLOR

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.no_color:
        _NO_COLOR = True

    if not args.command:
        parser.print_help()
        return 2

    if args.command == "report":
        return cmd_report(args)
    elif args.command == "chain":
        return cmd_chain(args)
    elif args.command == "attestation":
        return cmd_attestation(args)
    elif args.command == "inclusion-proof":
        return cmd_inclusion_proof(args)
    elif args.command == "bundle":
        return cmd_bundle(args)
    else:
        parser.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
