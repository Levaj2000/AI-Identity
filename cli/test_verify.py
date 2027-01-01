#!/usr/bin/env python3
"""Comprehensive tests for ai_identity_verify.py.

Uses only unittest (stdlib). Covers:
  - HMAC computation with known test vectors
  - Report verification (valid / tampered)
  - Chain verification (valid / broken / empty)
  - Missing environment variable handling
  - JSON and human-readable output modes
  - Edge cases (empty chain, single entry, cost_estimate_usd null)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import unittest
from typing import Any
from unittest.mock import patch

# Import the CLI module from the same directory
sys.path.insert(0, os.path.dirname(__file__))
import contextlib

import ai_identity_verify as cli

# ── Test constants ──────────────────────────────────────────────────────

TEST_HMAC_KEY = "test-secret-key-for-verification"
TEST_HMAC_KEY_BYTES = TEST_HMAC_KEY.encode("utf-8")
TEST_AGENT_ID = "550e8400-e29b-41d4-a716-446655440000"
TEST_REPORT_ID = "fr-a1b2c3d4-20260310"
TEST_GENERATED_AT = "2026-04-08T21:10:37+00:00"


# ── Helpers ─────────────────────────────────────────────────────────────


def _make_report_signature(
    report_id: str = TEST_REPORT_ID,
    generated_at: str = TEST_GENERATED_AT,
    chain_valid: bool = True,
    total_entries: int = 3,
    entries_verified: int = 3,
    key: bytes = TEST_HMAC_KEY_BYTES,
) -> str:
    """Compute a report signature the same way the server does."""
    payload = json.dumps(
        {
            "entries_verified": entries_verified,
            "chain_valid": chain_valid,
            "generated_at": generated_at,
            "report_id": report_id,
            "total_entries": total_entries,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _make_entry_hash(
    agent_id: str,
    endpoint: str,
    method: str,
    decision: str,
    cost_estimate_usd: Any,
    latency_ms: Any,
    request_metadata: dict,
    created_at: str,
    prev_hash: str,
    key: bytes = TEST_HMAC_KEY_BYTES,
) -> str:
    """Compute an entry hash the same way the server does."""
    payload = {
        "agent_id": str(agent_id),
        "cost_estimate_usd": str(cost_estimate_usd) if cost_estimate_usd is not None else None,
        "created_at": created_at,
        "decision": decision,
        "endpoint": endpoint,
        "latency_ms": latency_ms,
        "method": method,
        "prev_hash": prev_hash,
        "request_metadata": request_metadata,
    }
    message = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _build_chain(count: int = 3) -> list[dict[str, Any]]:
    """Build a valid chain of audit entries."""
    entries = []
    prev_hash = "GENESIS"
    for i in range(count):
        created_at = f"2026-04-08T10:{i:02d}:00+00:00"
        cost = 0.001 * (i + 1) if i % 2 == 0 else None
        latency = 50 + i * 10
        metadata = {"status_code": 200, "model": "gpt-4"}

        entry_hash = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/v1/chat/completions",
            method="POST",
            decision="allow",
            cost_estimate_usd=cost,
            latency_ms=latency,
            request_metadata=metadata,
            created_at=created_at,
            prev_hash=prev_hash,
        )
        entries.append(
            {
                "id": i + 1,
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/chat/completions",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": cost,
                "latency_ms": latency,
                "request_metadata": metadata,
                "created_at": created_at,
                "entry_hash": entry_hash,
                "prev_hash": prev_hash,
            }
        )
        prev_hash = entry_hash
    return entries


def _build_partial_chain(count: int = 3, start_id: int = 50) -> list[dict[str, Any]]:
    """Build a valid partial chain (first entry does NOT start at GENESIS).

    Simulates an export that starts mid-chain, e.g. from entry #50.
    """
    # Create a fake "previous hash" that would come from the entry before the export
    fake_prev = _make_entry_hash(
        agent_id=TEST_AGENT_ID,
        endpoint="/v1/chat/completions",
        method="POST",
        decision="allow",
        cost_estimate_usd=0.001,
        latency_ms=40,
        request_metadata={"status_code": 200},
        created_at="2026-04-08T09:59:00+00:00",
        prev_hash="GENESIS",
    )

    entries = []
    prev_hash = fake_prev
    for i in range(count):
        created_at = f"2026-04-08T10:{i:02d}:00+00:00"
        cost = 0.001 * (i + 1) if i % 2 == 0 else None
        latency = 50 + i * 10
        metadata = {"status_code": 200, "model": "gpt-4"}
        entry_id = start_id + i

        entry_hash = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/v1/chat/completions",
            method="POST",
            decision="allow",
            cost_estimate_usd=cost,
            latency_ms=latency,
            request_metadata=metadata,
            created_at=created_at,
            prev_hash=prev_hash,
        )
        entries.append(
            {
                "id": entry_id,
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/chat/completions",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": cost,
                "latency_ms": latency,
                "request_metadata": metadata,
                "created_at": created_at,
                "entry_hash": entry_hash,
                "prev_hash": prev_hash,
            }
        )
        prev_hash = entry_hash
    return entries


def _build_report(entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build a valid ForensicsReportResponse-shaped dict."""
    if entries is None:
        entries = _build_chain(3)
    total = len(entries)
    sig = _make_report_signature(
        total_entries=total,
        entries_verified=total,
    )
    return {
        "report_id": TEST_REPORT_ID,
        "generated_at": TEST_GENERATED_AT,
        "events": entries,
        "chain_verification": {
            "valid": True,
            "chain_valid": True,
            "total_entries": total,
            "entries_verified": total,
            "message": "Chain integrity verified",
        },
        "report_signature": sig,
    }


def _write_json(data: Any) -> str:
    """Write data to a temporary JSON file, returning the path."""
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def _run_cmd(argv: list[str], env_key: str = TEST_HMAC_KEY) -> tuple[int, str, str]:
    """Run the CLI main() capturing stdout/stderr and return (exit_code, stdout, stderr)."""
    env_patch = {"AI_IDENTITY_HMAC_KEY": env_key} if env_key else {}
    stdout = io.StringIO()
    stderr = io.StringIO()
    with (
        patch.dict(os.environ, env_patch, clear=False),
        patch("sys.stdout", stdout),
        patch("sys.stderr", stderr),
    ):
        # Remove key if env_key is explicitly empty string
        if env_key == "":
            os.environ.pop("AI_IDENTITY_HMAC_KEY", None)
        try:
            code = cli.main(argv)
        except SystemExit as e:
            code = e.code if e.code is not None else 0
    return code, stdout.getvalue(), stderr.getvalue()


# ── Test: Known HMAC test vectors ───────────────────────────────────────


class TestHMACVectors(unittest.TestCase):
    """Verify that HMAC computations produce expected deterministic output."""

    def test_report_signature_known_vector(self):
        """Compute a report signature and verify it matches a known value."""
        sig = _make_report_signature(
            report_id="test-report-001",
            generated_at="2026-01-01T00:00:00+00:00",
            chain_valid=True,
            total_entries=10,
            entries_verified=10,
            key=b"known-test-key",
        )
        # Recompute the same way
        payload = json.dumps(
            {
                "entries_verified": 10,
                "chain_valid": True,
                "generated_at": "2026-01-01T00:00:00+00:00",
                "report_id": "test-report-001",
                "total_entries": 10,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        expected = hmac.new(b"known-test-key", payload, hashlib.sha256).hexdigest()
        self.assertEqual(sig, expected)
        # Deterministic — same inputs always produce same output
        sig2 = _make_report_signature(
            report_id="test-report-001",
            generated_at="2026-01-01T00:00:00+00:00",
            chain_valid=True,
            total_entries=10,
            entries_verified=10,
            key=b"known-test-key",
        )
        self.assertEqual(sig, sig2)

    def test_entry_hash_known_vector(self):
        """Compute an entry hash and verify deterministic output."""
        h1 = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/test",
            method="GET",
            decision="allow",
            cost_estimate_usd=None,
            latency_ms=42,
            request_metadata={},
            created_at="2026-01-01T00:00:00+00:00",
            prev_hash="GENESIS",
        )
        h2 = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/test",
            method="GET",
            decision="allow",
            cost_estimate_usd=None,
            latency_ms=42,
            request_metadata={},
            created_at="2026-01-01T00:00:00+00:00",
            prev_hash="GENESIS",
        )
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)  # SHA-256 hex digest

    def test_different_key_produces_different_hash(self):
        """Different HMAC keys produce different results."""
        h1 = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/test",
            method="GET",
            decision="allow",
            cost_estimate_usd=None,
            latency_ms=10,
            request_metadata={},
            created_at="2026-01-01T00:00:00+00:00",
            prev_hash="GENESIS",
            key=b"key-one",
        )
        h2 = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/test",
            method="GET",
            decision="allow",
            cost_estimate_usd=None,
            latency_ms=10,
            request_metadata={},
            created_at="2026-01-01T00:00:00+00:00",
            prev_hash="GENESIS",
            key=b"key-two",
        )
        self.assertNotEqual(h1, h2)

    def test_canonical_sort_order(self):
        """Canonical payload sorts keys alphabetically."""
        payload = cli._canonical_entry_payload(
            {
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/test",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": 0.05,
                "latency_ms": 100,
                "request_metadata": {"a": 1},
                "created_at": "2026-01-01T00:00:00+00:00",
            },
            "GENESIS",
        )
        decoded = json.loads(payload)
        keys = list(decoded.keys())
        self.assertEqual(keys, sorted(keys))

    def test_cost_estimate_string_conversion(self):
        """cost_estimate_usd is converted to string in payload."""
        payload = cli._canonical_entry_payload(
            {
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/test",
                "method": "GET",
                "decision": "allow",
                "cost_estimate_usd": 0.123,
                "latency_ms": None,
                "request_metadata": {},
                "created_at": "2026-01-01T00:00:00+00:00",
            },
            "GENESIS",
        )
        decoded = json.loads(payload)
        self.assertEqual(decoded["cost_estimate_usd"], "0.123")

    def test_cost_estimate_null_stays_null(self):
        """cost_estimate_usd=None stays null in payload."""
        payload = cli._canonical_entry_payload(
            {
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/test",
                "method": "GET",
                "decision": "allow",
                "cost_estimate_usd": None,
                "latency_ms": None,
                "request_metadata": {},
                "created_at": "2026-01-01T00:00:00+00:00",
            },
            "GENESIS",
        )
        decoded = json.loads(payload)
        self.assertIsNone(decoded["cost_estimate_usd"])


# ── Test: Report verification ───────────────────────────────────────────


class TestReportVerification(unittest.TestCase):
    """Test the report subcommand."""

    def test_valid_report(self):
        """A correctly signed report returns exit code 0."""
        report = _build_report()
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 0)
            self.assertIn("VALID", out)
        finally:
            os.unlink(path)

    def test_valid_report_json_output(self):
        """JSON output for a valid report includes signature_valid=true."""
        report = _build_report()
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--json", "report", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["result"], "valid")
            self.assertTrue(result["details"]["signature_valid"])
        finally:
            os.unlink(path)

    def test_tampered_report_id(self):
        """Changing the report_id invalidates the signature."""
        report = _build_report()
        report["report_id"] = "tampered-id"
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 1)
            self.assertIn("INVALID", out)
        finally:
            os.unlink(path)

    def test_tampered_entries_count(self):
        """Changing total_entries invalidates the signature."""
        report = _build_report()
        report["chain_verification"]["total_entries"] = 9999
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 1)
        finally:
            os.unlink(path)

    def test_tampered_signature(self):
        """A corrupted signature string is detected."""
        report = _build_report()
        report["report_signature"] = "0" * 64
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 1)
        finally:
            os.unlink(path)

    def test_tampered_chain_valid_flag(self):
        """Flipping chain_valid from true to false is detected."""
        report = _build_report()
        report["chain_verification"]["chain_valid"] = False
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 1)
        finally:
            os.unlink(path)

    def test_wrong_hmac_key(self):
        """Using the wrong HMAC key produces an invalid result."""
        report = _build_report()
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path], env_key="wrong-key")
            self.assertEqual(code, 1)
        finally:
            os.unlink(path)

    def test_missing_fields(self):
        """A JSON file missing required fields exits with code 2."""
        path = _write_json({"some": "data"})
        try:
            code, out, err = _run_cmd(["report", path])
            self.assertEqual(code, 2)
            self.assertIn("missing", err.lower())
        finally:
            os.unlink(path)

    def test_verbose_shows_hashes(self):
        """Verbose mode shows expected and actual hashes."""
        report = _build_report()
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "--verbose", "report", path])
            self.assertEqual(code, 0)
            self.assertIn("Expected:", out)
            self.assertIn("Got:", out)
        finally:
            os.unlink(path)


# ── Test: Chain verification ────────────────────────────────────────────


class TestChainVerification(unittest.TestCase):
    """Test the chain subcommand."""

    def test_valid_chain(self):
        """A valid chain returns exit code 0."""
        entries = _build_chain(5)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("5/5", out)
        finally:
            os.unlink(path)

    def test_valid_chain_json(self):
        """JSON output for a valid chain."""
        entries = _build_chain(3)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["result"], "valid")
            self.assertTrue(result["details"]["chain_intact"])
            self.assertEqual(result["details"]["entries_verified"], 3)
        finally:
            os.unlink(path)

    def test_tampered_entry_hash(self):
        """Tampering with an entry_hash breaks the chain."""
        entries = _build_chain(5)
        entries[2]["entry_hash"] = "0" * 64  # corrupt middle entry
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("2/5", out)  # only first 2 verified
        finally:
            os.unlink(path)

    def test_tampered_entry_data(self):
        """Changing an entry's data field breaks the chain at that entry."""
        entries = _build_chain(5)
        entries[1]["decision"] = "deny"  # tamper with data
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("1/5", out)  # only first entry verified
        finally:
            os.unlink(path)

    def test_tampered_prev_hash(self):
        """Changing prev_hash breaks the chain."""
        entries = _build_chain(3)
        entries[1]["prev_hash"] = "bad" * 21 + "x"  # wrong prev link
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_deleted_entry(self):
        """Removing an entry from the middle breaks the chain."""
        entries = _build_chain(5)
        del entries[2]  # remove middle entry
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_empty_chain(self):
        """An empty chain returns exit code 0."""
        path = _write_json([])
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
        finally:
            os.unlink(path)

    def test_single_entry_chain(self):
        """A single valid entry chain verifies correctly."""
        entries = _build_chain(1)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("1/1", out)
        finally:
            os.unlink(path)

    def test_chain_in_report_envelope(self):
        """Chain command extracts entries from a report-shaped JSON."""
        report = _build_report(_build_chain(3))
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
        finally:
            os.unlink(path)

    def test_wrong_key_breaks_chain(self):
        """Using the wrong HMAC key breaks chain verification."""
        entries = _build_chain(3)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path], env_key="wrong-key")
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_chain_json_broken(self):
        """JSON output for a broken chain includes break_at details."""
        entries = _build_chain(5)
        entries[3]["decision"] = "deny"
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 1)
            result = json.loads(out)
            self.assertEqual(result["result"], "broken")
            self.assertFalse(result["details"]["chain_intact"])
            self.assertIn("break_at", result["details"])
            self.assertEqual(result["details"]["break_at"]["index"], 3)
        finally:
            os.unlink(path)


# ── Test: Per-org chain verification ──────────────────────────────────


def _build_org_chain(
    count: int = 3, start_seq: int = 1, start_prev: str = "GENESIS"
) -> list[dict[str, Any]]:
    """Build a valid per-org chain (uses prev_hash_org/entry_hash_org/org_chain_seq).

    Mirrors what the forensics bundle exports after Phase 1 of the per-org
    migration. start_seq=1 + start_prev=GENESIS means the export covers
    the org's first row; otherwise simulates a time-windowed slice.
    """
    entries = []
    prev_hash_org = start_prev
    for i in range(count):
        seq = start_seq + i
        created_at = f"2026-04-08T10:{i:02d}:00+00:00"
        cost = 0.001 * (i + 1) if i % 2 == 0 else None
        latency = 50 + i * 10
        metadata = {"status_code": 200, "model": "gpt-4"}

        # entry_hash_org uses the same canonical-form math as entry_hash,
        # just with prev_hash_org substituted into the prev_hash slot.
        entry_hash_org = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/v1/chat/completions",
            method="POST",
            decision="allow",
            cost_estimate_usd=cost,
            latency_ms=latency,
            request_metadata=metadata,
            created_at=created_at,
            prev_hash=prev_hash_org,
        )
        entries.append(
            {
                "id": i + 1,
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/chat/completions",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": cost,
                "latency_ms": latency,
                "request_metadata": metadata,
                "created_at": created_at,
                # Per-org chain fields — CLI prefers these when present
                "prev_hash_org": prev_hash_org,
                "entry_hash_org": entry_hash_org,
                "org_chain_seq": seq,
                # Global chain fields kept so legacy --global path still works
                "entry_hash": entry_hash_org,
                "prev_hash": prev_hash_org,
            }
        )
        prev_hash_org = entry_hash_org
    return entries


class TestPerOrgChainVerification(unittest.TestCase):
    """Per-org chain verification — sequence-gap detection + linkage."""

    def test_valid_per_org_chain(self):
        entries = _build_org_chain(5)
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("Per-org", out)
        finally:
            os.unlink(path)

    def test_per_org_used_by_default_when_fields_present(self):
        """Exports with per-org fields should auto-route to per-org verify."""
        entries = _build_org_chain(3)
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["details"]["mode"], "per-org")
        finally:
            os.unlink(path)

    def test_sequence_gap_detected(self):
        """Deleting a middle entry shows up as a sequence gap — the per-org
        completeness proof the global chain couldn't deliver."""
        entries = _build_org_chain(5)
        del entries[2]  # seq=3 disappears
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("sequence gap", out)
        finally:
            os.unlink(path)

    def test_tampered_entry_hash_org_detected(self):
        entries = _build_org_chain(4)
        entries[2]["entry_hash_org"] = "0" * 64
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_partial_window_starts_at_arbitrary_seq(self):
        """Time-windowed exports start at seq=N, not 1. Linkage anchors at
        the first entry's prev_hash_org."""
        entries = _build_org_chain(3, start_seq=42, start_prev="a" * 64)
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("42 → 44", out)
        finally:
            os.unlink(path)

    def test_global_flag_forces_legacy_verify(self):
        """--global skips per-org and uses the legacy global chain path."""
        entries = _build_org_chain(3)
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", "--global", path])
            self.assertEqual(code, 0)
            # Legacy "Full" mode label, not per-org
            self.assertNotIn("Per-org", out)
        finally:
            os.unlink(path)


class TestPartialChainVerification(unittest.TestCase):
    """Test partial chain verification (entries not starting from genesis)."""

    def test_single_entry_valid(self):
        """A single valid partial entry returns exit code 0 and ENTRY VERIFIED."""
        entries = _build_partial_chain(count=1, start_id=96)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("ENTRY VERIFIED", out)
            self.assertIn("1/1", out)
            self.assertIn("Partial", out)
            self.assertIn("entry #96", out)
            self.assertIn("Entry hash matches HMAC computation", out)
            self.assertIn("Chain linkage cannot be fully verified", out)
        finally:
            os.unlink(path)

    def test_single_entry_tampered(self):
        """A tampered single partial entry returns exit code 1 and ENTRY TAMPERED."""
        entries = _build_partial_chain(count=1, start_id=96)
        entries[0]["decision"] = "deny"  # tamper with data
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("ENTRY TAMPERED", out)
            self.assertIn("0/1", out)
            self.assertIn("Entry #96", out)
        finally:
            os.unlink(path)

    def test_multi_entry_partial_chain_valid(self):
        """A valid multi-entry partial chain returns exit code 0 and PARTIAL CHAIN INTACT."""
        entries = _build_partial_chain(count=5, start_id=50)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("PARTIAL CHAIN INTACT", out)
            self.assertIn("5/5", out)
            self.assertIn("Partial", out)
            self.assertIn("entry #50", out)
            self.assertIn("All entry hashes valid and chain linkage", out)
        finally:
            os.unlink(path)

    def test_multi_entry_partial_chain_tampered(self):
        """A tampered entry in a partial chain returns exit code 1."""
        entries = _build_partial_chain(count=5, start_id=50)
        entries[2]["entry_hash"] = "0" * 64  # corrupt middle entry
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("TAMPERED", out)
        finally:
            os.unlink(path)

    def test_partial_chain_json_output(self):
        """JSON output for partial chain includes mode=partial."""
        entries = _build_partial_chain(count=3, start_id=50)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["result"], "partial_valid")
            self.assertEqual(result["details"]["mode"], "partial")
            self.assertTrue(result["details"]["chain_intact"])
            self.assertEqual(result["details"]["entries_verified"], 3)
            self.assertEqual(result["details"]["partial_start_entry"], 50)
        finally:
            os.unlink(path)

    def test_single_entry_tampered_json_output(self):
        """JSON output for a tampered partial entry includes mode=partial and tampered info."""
        entries = _build_partial_chain(count=1, start_id=96)
        entries[0]["decision"] = "deny"
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 1)
            result = json.loads(out)
            self.assertEqual(result["result"], "entry_tampered")
            self.assertEqual(result["details"]["mode"], "partial")
            self.assertFalse(result["details"]["chain_intact"])
            self.assertEqual(result["details"]["entries_verified"], 0)
            self.assertIn("tampered_entries", result["details"])
        finally:
            os.unlink(path)

    def test_full_chain_still_works(self):
        """A full chain (starting at GENESIS) still works with the existing logic."""
        entries = _build_chain(5)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["details"]["mode"], "full")
            self.assertTrue(result["details"]["chain_intact"])
        finally:
            os.unlink(path)

    def test_full_chain_broken_still_detected(self):
        """A broken full chain is still detected correctly."""
        entries = _build_chain(5)
        entries[2]["decision"] = "deny"
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 1)
            result = json.loads(out)
            self.assertEqual(result["details"]["mode"], "full")
            self.assertEqual(result["result"], "broken")
        finally:
            os.unlink(path)

    def test_expected_prev_hash_valid_anchor(self):
        """--expected-prev-hash matches the first entry's prev_hash: anchor_verified=True, exit 0."""
        entries = _build_partial_chain(count=3, start_id=50)
        known_prev = entries[0]["prev_hash"]
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path, "--expected-prev-hash", known_prev])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertTrue(result["details"]["anchor_verified"])
            self.assertEqual(result["result"], "partial_valid")
        finally:
            os.unlink(path)

    def test_expected_prev_hash_wrong_anchor(self):
        """--expected-prev-hash mismatch: anchor_verified=False, exit 1 even if entries are valid."""
        entries = _build_partial_chain(count=3, start_id=50)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path, "--expected-prev-hash", "a" * 64])
            self.assertEqual(code, 1)
            result = json.loads(out)
            self.assertFalse(result["details"]["anchor_verified"])
        finally:
            os.unlink(path)

    def test_expected_prev_hash_not_supplied(self):
        """Without --expected-prev-hash, anchor_verified is absent from output."""
        entries = _build_partial_chain(count=2, start_id=10)
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertNotIn("anchor_verified", result["details"])
        finally:
            os.unlink(path)


# ── Test: Environment variable handling ─────────────────────────────────


class TestEnvVarHandling(unittest.TestCase):
    """Test missing/empty HMAC key behaviour."""

    def test_missing_env_var_report(self):
        """Missing AI_IDENTITY_HMAC_KEY exits with code 2 and clear message."""
        report = _build_report()
        path = _write_json(report)
        try:
            env = os.environ.copy()
            env.pop("AI_IDENTITY_HMAC_KEY", None)
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=True),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
            ):
                try:
                    cli.main(["report", path])
                except SystemExit as e:
                    code = e.code
            self.assertEqual(code, 2)
            self.assertIn("AI_IDENTITY_HMAC_KEY", stderr.getvalue())
        finally:
            os.unlink(path)

    def test_missing_env_var_chain(self):
        """Missing key for chain command also exits with code 2."""
        entries = _build_chain(1)
        path = _write_json(entries)
        try:
            env = os.environ.copy()
            env.pop("AI_IDENTITY_HMAC_KEY", None)
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=True),
                patch("sys.stdout", io.StringIO()),
                patch("sys.stderr", stderr),
            ):
                try:
                    cli.main(["chain", path])
                except SystemExit as e:
                    code = e.code
            self.assertEqual(code, 2)
            self.assertIn("AI_IDENTITY_HMAC_KEY", stderr.getvalue())
        finally:
            os.unlink(path)


# ── Test: CLI argument parsing ──────────────────────────────────────────


class TestCLIParsing(unittest.TestCase):
    """Test CLI argument parsing edge cases."""

    def test_no_command_shows_help(self):
        """No subcommand exits with code 2."""
        code, out, err = _run_cmd([])
        self.assertEqual(code, 2)

    def test_invalid_json_file(self):
        """An invalid JSON file exits with code 2."""
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            f.write("not valid json{{{")
        try:
            code, out, err = _run_cmd(["report", path])
            self.assertEqual(code, 2)
            self.assertIn("Invalid JSON", err)
        finally:
            os.unlink(path)

    def test_nonexistent_file(self):
        """A nonexistent file exits with code 2."""
        code, out, err = _run_cmd(["report", "/tmp/nonexistent_file_12345.json"])
        self.assertEqual(code, 2)
        self.assertIn("not found", err.lower())

    def test_version_flag(self):
        """--version prints version."""
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
            contextlib.suppress(SystemExit),
        ):
            cli.main(["--version"])
        combined = stdout.getvalue() + stderr.getvalue()
        self.assertIn(cli.__version__, combined)


# ── Test: Cross-validation with server logic ────────────────────────────


class TestServerCompatibility(unittest.TestCase):
    """Ensure CLI computations match the server implementation exactly."""

    def test_report_payload_canonical_form(self):
        """Canonical report payload matches expected JSON string."""
        payload = cli._canonical_report_payload(
            report_id="rpt-001",
            generated_at="2026-01-01T00:00:00+00:00",
            chain_valid=True,
            total_entries=5,
            entries_verified=5,
        )
        # Decode and verify structure
        decoded = json.loads(payload)
        keys = list(decoded.keys())
        self.assertEqual(keys, sorted(keys), "Keys must be alphabetically sorted")
        # No spaces in compact format
        self.assertNotIn(": ", payload.decode())
        self.assertNotIn(", ", payload.decode())

    def test_entry_payload_canonical_form(self):
        """Canonical entry payload matches server's _canonical_payload."""
        payload = cli._canonical_entry_payload(
            {
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/chat/completions",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": 0.05,
                "latency_ms": 100,
                "request_metadata": {"model": "gpt-4"},
                "created_at": "2026-04-08T10:00:00+00:00",
            },
            "GENESIS",
        )
        decoded = json.loads(payload)
        # Verify the exact same fields the server includes
        expected_keys = [
            "agent_id",
            "cost_estimate_usd",
            "created_at",
            "decision",
            "endpoint",
            "latency_ms",
            "method",
            "prev_hash",
            "request_metadata",
        ]
        self.assertEqual(list(decoded.keys()), expected_keys)
        # cost_estimate_usd as string
        self.assertEqual(decoded["cost_estimate_usd"], "0.05")
        # prev_hash included
        self.assertEqual(decoded["prev_hash"], "GENESIS")

    def test_genesis_constant(self):
        """GENESIS sentinel matches server constant."""
        self.assertEqual(cli.GENESIS, "GENESIS")

    def test_chain_links_correctly(self):
        """Each entry's prev_hash equals the previous entry's entry_hash."""
        entries = _build_chain(5)
        self.assertEqual(entries[0]["prev_hash"], "GENESIS")
        for i in range(1, len(entries)):
            self.assertEqual(
                entries[i]["prev_hash"],
                entries[i - 1]["entry_hash"],
                f"Entry {i} prev_hash should equal entry {i - 1} entry_hash",
            )


# ── Test: Timestamp normalization (Z vs +00:00) ──────────────────────────


class TestTimestampNormalization(unittest.TestCase):
    """Verify that Z-suffix timestamps produce the same HMAC as +00:00."""

    def test_normalize_z_to_offset(self):
        """_normalize_timestamp converts Z to +00:00."""
        self.assertEqual(
            cli._normalize_timestamp("2026-04-06T15:33:58.228487Z"),
            "2026-04-06T15:33:58.228487+00:00",
        )

    def test_normalize_already_offset(self):
        """_normalize_timestamp is a no-op for +00:00."""
        ts = "2026-04-06T15:33:58.228487+00:00"
        self.assertEqual(cli._normalize_timestamp(ts), ts)

    def test_normalize_no_tz(self):
        """_normalize_timestamp is a no-op for timestamps without timezone."""
        ts = "2026-04-06T15:33:58.228487"
        self.assertEqual(cli._normalize_timestamp(ts), ts)

    def test_entry_hash_z_matches_offset(self):
        """An entry with Z timestamp produces the same hash as +00:00."""
        entry_z = {
            "agent_id": TEST_AGENT_ID,
            "endpoint": "/v1/chat/completions",
            "method": "POST",
            "decision": "allow",
            "cost_estimate_usd": 0.001,
            "latency_ms": 50,
            "request_metadata": {"status_code": 200},
            "created_at": "2026-04-06T15:33:58.228487Z",
        }
        entry_offset = dict(entry_z, created_at="2026-04-06T15:33:58.228487+00:00")

        hash_z = cli._compute_entry_hash(TEST_HMAC_KEY_BYTES, entry_z, "GENESIS")
        hash_offset = cli._compute_entry_hash(TEST_HMAC_KEY_BYTES, entry_offset, "GENESIS")
        self.assertEqual(hash_z, hash_offset)

    def test_report_signature_z_matches_offset(self):
        """A report with Z generated_at produces the same signature as +00:00."""
        sig_z = cli._compute_report_signature(
            TEST_HMAC_KEY_BYTES,
            report_id="rpt-001",
            generated_at="2026-04-08T21:10:37Z",
            chain_valid=True,
            total_entries=3,
            entries_verified=3,
        )
        sig_offset = cli._compute_report_signature(
            TEST_HMAC_KEY_BYTES,
            report_id="rpt-001",
            generated_at="2026-04-08T21:10:37+00:00",
            chain_valid=True,
            total_entries=3,
            entries_verified=3,
        )
        self.assertEqual(sig_z, sig_offset)

    def test_chain_with_z_timestamps_verifies(self):
        """A full chain exported with Z timestamps verifies correctly."""
        # Build a chain with +00:00 (server-side), then convert to Z (JSON export)
        entries = _build_chain(3)
        for e in entries:
            e["created_at"] = e["created_at"].replace("+00:00", "Z")
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
        finally:
            os.unlink(path)

    def test_partial_chain_with_z_timestamps_verifies(self):
        """A partial chain exported with Z timestamps verifies correctly."""
        entries = _build_partial_chain(count=3, start_id=50)
        for e in entries:
            e["created_at"] = e["created_at"].replace("+00:00", "Z")
        path = _write_json(entries)
        try:
            code, out, err = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("PARTIAL CHAIN INTACT", out)
        finally:
            os.unlink(path)

    def test_report_with_z_generated_at_verifies(self):
        """A report exported with Z generated_at verifies correctly."""
        report = _build_report()
        report["generated_at"] = report["generated_at"].replace("+00:00", "Z")
        path = _write_json(report)
        try:
            code, out, err = _run_cmd(["--no-color", "report", path])
            self.assertEqual(code, 0)
            self.assertIn("VALID", out)
        finally:
            os.unlink(path)


# ── Attestation verification tests ──────────────────────────────────────


def _have_cryptography() -> bool:
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return False
    return True


class TestMissingCryptographyGuard(unittest.TestCase):
    """The public-key commands must exit cleanly — not traceback — when the
    `cryptography` package is absent (stdlib-only installs, e.g. macOS
    system python3).

    We simulate absence by masking every cached cryptography module with
    None in sys.modules, which makes any `import cryptography...` raise
    ImportError regardless of whether the package is installed.
    """

    def _blocked_modules(self) -> dict[str, None]:
        blocked: dict[str, None] = {"cryptography": None}
        for name in list(sys.modules):
            if name == "cryptography" or name.startswith("cryptography."):
                blocked[name] = None
        return blocked

    def test_inclusion_proof_exits_cleanly_without_cryptography(self):
        checkpoints_path = _write_json([{"merkle_root": "ab" * 32, "envelope": {}}])
        proofs_path = _write_json({"proofs": [], "pending": []})
        try:
            with patch.dict(sys.modules, self._blocked_modules()):
                code, out, err = _run_cmd(
                    [
                        "--no-color",
                        "inclusion-proof",
                        "--checkpoints",
                        checkpoints_path,
                        "--proofs",
                        proofs_path,
                        "--jwks",
                        proofs_path,
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("`inclusion-proof` command requires the `cryptography` package", err)
            self.assertIn("pip install cryptography", err)
            self.assertNotIn("Traceback", out + err)
        finally:
            os.unlink(checkpoints_path)
            os.unlink(proofs_path)

    def test_attestation_exits_cleanly_without_cryptography(self):
        envelope_path = _write_json({"payloadType": "x", "signatures": []})
        try:
            with patch.dict(sys.modules, self._blocked_modules()):
                code, out, err = _run_cmd(
                    ["--no-color", "attestation", envelope_path, "--pubkey", envelope_path]
                )
            self.assertEqual(code, 2)
            self.assertIn("`attestation` command requires the `cryptography` package", err)
            self.assertIn("pip install cryptography", err)
            self.assertNotIn("Traceback", out + err)
        finally:
            os.unlink(envelope_path)


# ---------------------------------------------------------------------------
# Test-local attestation signer.
#
# Until September 2026 these tests imported the platform's signer
# (common/schemas/forensic_attestation.py) so the envelope handed to the CLI
# was produced by the same code path as production. The platform now lives in
# a private repository, so the signing side is reproduced here and must stay
# in step with it:
#
#   payload bytes  = RFC 8785 (JCS) canonical JSON of the v1 payload dict
#   signing input  = DSSE PAE: "DSSEv1 " len(type) " " type " " len(body) " " body
#   signature      = DER-encoded ECDSA-P256-SHA256 over the signing input
#   envelope       = {payloadType, payload (b64), signatures: [{keyid, sig (b64)}]}
#
# The v1 payload holds only strings and integers, so json.dumps with sorted
# keys, no whitespace, and ensure_ascii=False is byte-identical to JCS for it.
# Drift between this and the platform signer surfaces as a CLI verification
# failure against a production envelope, which is the failure we want loud.
# ---------------------------------------------------------------------------

_ATTESTATION_PAYLOAD_TYPE = "application/vnd.ai-identity.attestation+json"


def _rfc3339_z(dt: Any) -> str:
    """RFC 3339 with a Z suffix, microseconds dropped, as the platform emits."""
    import datetime as _datetime

    if dt.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return (
        dt.astimezone(_datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    )


class _AttestationPayloadV1:
    """The signed content of a v1 forensic attestation. Every field is required."""

    def __init__(
        self,
        *,
        session_id: Any,
        org_id: Any,
        evidence_chain_hash: str,
        first_audit_id: int,
        last_audit_id: int,
        event_count: int,
        session_start: Any,
        session_end: Any,
        signed_at: Any,
        signer_key_id: str,
    ) -> None:
        self.schema_version = 1
        self.session_id = session_id
        self.org_id = org_id
        self.evidence_chain_hash = evidence_chain_hash
        self.first_audit_id = first_audit_id
        self.last_audit_id = last_audit_id
        self.event_count = event_count
        self.session_start = session_start
        self.session_end = session_end
        self.signed_at = signed_at
        self.signer_key_id = signer_key_id

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": str(self.session_id),
            "org_id": str(self.org_id),
            "evidence_chain_hash": self.evidence_chain_hash,
            "first_audit_id": self.first_audit_id,
            "last_audit_id": self.last_audit_id,
            "event_count": self.event_count,
            "session_start": _rfc3339_z(self.session_start),
            "session_end": _rfc3339_z(self.session_end),
            "signed_at": _rfc3339_z(self.signed_at),
            "signer_key_id": self.signer_key_id,
        }


def _pae(payload_type: str, payload_bytes: bytes) -> bytes:
    """DSSE Pre-Authentication Encoding."""
    type_bytes = payload_type.encode("utf-8")
    return (
        b"DSSEv1 "
        + str(len(type_bytes)).encode("ascii")
        + b" "
        + type_bytes
        + b" "
        + str(len(payload_bytes)).encode("ascii")
        + b" "
        + payload_bytes
    )


def _local_ecdsa_signer(private_key: Any) -> Any:
    """Wrap an in-memory P-256 or P-384 private key as a (bytes) -> DER signature callable."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    digest = {"secp256r1": hashes.SHA256, "secp384r1": hashes.SHA384}[private_key.curve.name]

    def _sign(message: bytes) -> bytes:
        return private_key.sign(message, ec.ECDSA(digest()))

    return _sign


def _sign_payload(payload: _AttestationPayloadV1, signer: Any) -> dict[str, Any]:
    """Produce a DSSE envelope dict for ``payload`` using ``signer``."""
    payload_bytes = json.dumps(
        payload.to_canonical_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    signature_der = signer(_pae(_ATTESTATION_PAYLOAD_TYPE, payload_bytes))
    return {
        "payloadType": _ATTESTATION_PAYLOAD_TYPE,
        "payload": base64.b64encode(payload_bytes).decode("ascii"),
        "signatures": [
            {
                "keyid": payload.signer_key_id,
                "sig": base64.b64encode(signature_der).decode("ascii"),
            }
        ],
    }


@unittest.skipUnless(_have_cryptography(), "cryptography package not installed")
class TestAttestationVerification(unittest.TestCase):
    """End-to-end tests for the `attestation` subcommand.

    The envelope handed to the CLI is produced by the test-local signer
    defined above this class, which reproduces the platform's signing
    algorithm step for step (see its comment for what it mirrors).
    """

    CURVE, CRV, ALG, COORD_BYTES = "SECP256R1", "P-256", "ES256", 32

    @classmethod
    def setUpClass(cls):
        import uuid
        from datetime import datetime as _dt
        from datetime import timezone as _tz

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        cls._uuid = uuid
        cls._dt = _dt
        cls._tz = _tz
        cls._AttestationPayloadV1 = _AttestationPayloadV1
        # Wrap callables in staticmethod so Python doesn't try to bind
        # them to `self` when accessed via instance attribute lookup.
        cls._sign_payload = staticmethod(_sign_payload)
        cls._local_ecdsa_signer = staticmethod(_local_ecdsa_signer)
        cls._serialization = serialization
        cls._ec = ec

        # Fresh keypair for the whole suite — the envelope and JWKS
        # always agree on key identity.
        cls._private_key = ec.generate_private_key(getattr(ec, cls.CURVE)())
        cls._pub_pem = cls._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

        import hashlib as _hashlib

        pub_der = cls._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        cls._kid = "local:" + _hashlib.sha256(pub_der).hexdigest()

    # Factories ---------------------------------------------------------

    def _build_envelope(self, *, kid: str | None = None) -> dict[str, Any]:
        now = self._dt.now(self._tz.utc)
        payload = self._AttestationPayloadV1(
            session_id=self._uuid.UUID("b8f2c1a0-4e6d-4e2a-9f1a-3c2b0d4e8f7a"),
            org_id=self._uuid.UUID("f1e2d3c4-b5a6-4798-8877-66554433abcd"),
            evidence_chain_hash="3b7e0a6f4a9d8c2e5b1f0d3c6a8b9e2d1f4c7a0b3d6e9f2a5c8b1d4e7a0b3c6d",
            first_audit_id=104821,
            last_audit_id=104827,
            event_count=7,
            session_start=now,
            session_end=now,
            signed_at=now,
            signer_key_id=kid or self._kid,
        )
        return self._sign_payload(payload, self._local_ecdsa_signer(self._private_key))

    def _write_pem(self, pem_bytes: bytes) -> str:
        fd, path = tempfile.mkstemp(suffix=".pem")
        with os.fdopen(fd, "wb") as f:
            f.write(pem_bytes)
        return path

    def _write_jwks(self, kid: str, pub_pem: bytes) -> str:
        """Build a minimal JWKS containing one EC entry."""
        public_key = self._serialization.load_pem_public_key(pub_pem)
        nums = public_key.public_numbers()
        x_b = nums.x.to_bytes(self.COORD_BYTES, "big")
        y_b = nums.y.to_bytes(self.COORD_BYTES, "big")
        jwks = {
            "keys": [
                {
                    "kty": "EC",
                    "crv": self.CRV,
                    "x": base64.urlsafe_b64encode(x_b).rstrip(b"=").decode(),
                    "y": base64.urlsafe_b64encode(y_b).rstrip(b"=").decode(),
                    "kid": kid,
                    "alg": self.ALG,
                    "use": "sig",
                }
            ]
        }
        return _write_json(jwks)

    # Tests -------------------------------------------------------------

    def test_valid_envelope_with_pubkey(self):
        envelope_path = _write_json(self._build_envelope())
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("VALID", out)
            self.assertIn("Audit range:", out)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_valid_envelope_with_jwks(self):
        envelope_path = _write_json(self._build_envelope())
        jwks_path = self._write_jwks(self._kid, self._pub_pem)
        try:
            code, out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--jwks", jwks_path]
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("VALID", out)
        finally:
            os.unlink(envelope_path)
            os.unlink(jwks_path)

    def test_api_response_wrapper_unwraps_and_verifies(self):
        """The full GET /api/v1/sessions/{id}/attestation response body
        (AttestationResponse — envelope nested under `envelope`) verifies
        as-is, and the output mentions the unwrap."""
        envelope = self._build_envelope()
        wrapper = {
            "id": 42,
            "org_id": "f1e2d3c4-b5a6-4798-8877-66554433abcd",
            "session_id": "b8f2c1a0-4e6d-4e2a-9f1a-3c2b0d4e8f7a",
            "first_audit_id": 104821,
            "last_audit_id": 104827,
            "event_count": 7,
            "signer_key_id": self._kid,
            "envelope": envelope,
        }
        wrapper_path = _write_json(wrapper)
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, out, err = _run_cmd(
                ["--no-color", "attestation", wrapper_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("VALID", out)
            self.assertIn("API response detected", out)

            # JSON mode carries the unwrap flag in details.
            code, out, err = _run_cmd(
                ["--no-color", "--json", "attestation", wrapper_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 0, msg=err)
            parsed = json.loads(out)
            self.assertEqual(parsed["result"], "valid")
            self.assertIs(parsed["details"]["unwrapped_envelope"], True)
        finally:
            os.unlink(wrapper_path)
            os.unlink(pub_path)

    def test_bare_envelope_does_not_mention_unwrap(self):
        """A bare DSSE envelope keeps working with no unwrap note or flag."""
        envelope_path = _write_json(self._build_envelope())
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("VALID", out)
            self.assertNotIn("API response detected", out)

            code, out, err = _run_cmd(
                ["--no-color", "--json", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 0, msg=err)
            parsed = json.loads(out)
            self.assertNotIn("unwrapped_envelope", parsed["details"])
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_tampered_payload_fails(self):
        """Re-encode the payload with a changed field but keep the original
        signature → signature check must reject it.

        We mutate inside a value (not a structural byte) so JSON parsing
        still succeeds and the CLI reaches the ECDSA verify step.
        """
        envelope = self._build_envelope()
        raw = base64.b64decode(envelope["payload"])
        payload_json = json.loads(raw)
        payload_json["event_count"] = payload_json["event_count"] + 1
        envelope["payload"] = base64.b64encode(
            json.dumps(payload_json, separators=(",", ":")).encode("utf-8")
        ).decode()
        envelope_path = _write_json(envelope)
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, out, _err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 1)
            self.assertIn("INVALID", out)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_wrong_pubkey_fails(self):
        """Correct envelope, different key → signature invalid."""
        envelope_path = _write_json(self._build_envelope())
        other_key = self._ec.generate_private_key(self._ec.SECP256R1())
        other_pem = other_key.public_key().public_bytes(
            encoding=self._serialization.Encoding.PEM,
            format=self._serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pub_path = self._write_pem(other_pem)
        try:
            code, out, _err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 1)
            self.assertIn("INVALID", out)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_unknown_kid_in_jwks(self):
        """JWKS has no entry for the envelope's kid → exit 1 with useful msg."""
        envelope_path = _write_json(self._build_envelope())
        # JWKS advertises a different kid for the same key
        jwks_path = self._write_jwks("local:wrong-kid", self._pub_pem)
        try:
            code, _out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--jwks", jwks_path]
            )
            self.assertEqual(code, 1)
            self.assertIn("no key with kid", err)
        finally:
            os.unlink(envelope_path)
            os.unlink(jwks_path)

    def test_wrong_schema_version_rejected(self):
        """A v2 envelope must be rejected by a v1 CLI, not silently accepted."""
        envelope = self._build_envelope()
        # Rebuild the payload with schema_version=2 and re-base64 (no
        # re-sign needed — the test checks that schema is validated
        # before the signature would even pass).
        payload_bytes = base64.b64decode(envelope["payload"])
        payload_json = json.loads(payload_bytes)
        payload_json["schema_version"] = 2
        envelope["payload"] = base64.b64encode(
            json.dumps(payload_json, separators=(",", ":")).encode()
        ).decode()
        envelope_path = _write_json(envelope)
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, _out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 1)
            self.assertIn("Unsupported schema_version", err)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_bad_payload_type_rejected(self):
        """Non-attestation DSSE envelope is rejected with exit 1."""
        envelope = self._build_envelope()
        envelope["payloadType"] = "application/vnd.other+json"
        envelope_path = _write_json(envelope)
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, _out, err = _run_cmd(
                ["--no-color", "attestation", envelope_path, "--pubkey", pub_path]
            )
            self.assertEqual(code, 1)
            self.assertIn("Unexpected payloadType", err)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)

    def test_missing_key_source_usage_error(self):
        envelope_path = _write_json(self._build_envelope())
        try:
            code, _out, err = _run_cmd(["--no-color", "attestation", envelope_path])
            self.assertEqual(code, 2)
            self.assertIn("--pubkey", err)
            self.assertIn("--jwks", err)
        finally:
            os.unlink(envelope_path)

    def test_json_output_valid(self):
        envelope_path = _write_json(self._build_envelope())
        pub_path = self._write_pem(self._pub_pem)
        try:
            code, out, _err = _run_cmd(
                [
                    "--no-color",
                    "--json",
                    "attestation",
                    envelope_path,
                    "--pubkey",
                    pub_path,
                ]
            )
            self.assertEqual(code, 0)
            parsed = json.loads(out)
            self.assertEqual(parsed["result"], "valid")
            self.assertEqual(parsed["command"], "attestation")
            self.assertTrue(parsed["details"]["signature_valid"])
            self.assertEqual(parsed["details"]["event_count"], 7)
        finally:
            os.unlink(envelope_path)
            os.unlink(pub_path)


# ── Test: Key-epoch handling ────────────────────────────────────────────


KEY_A = "org-key-epoch-a"
KEY_B = "org-key-epoch-b"


def _fp(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _build_epoch_org_chain(segments: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Build a per-org chain spanning key epochs.

    ``segments`` is a list of (count, key) — e.g. [(2, KEY_A), (3, KEY_B)]
    yields 5 chained entries: the first two hashed under KEY_A, the rest
    under KEY_B, each stamped with its key's fingerprint (mirroring what
    the server exports after key-epoch tracking).
    """
    entries = []
    prev_hash_org = "GENESIS"
    seq = 1
    for count, key in segments:
        for _ in range(count):
            created_at = f"2026-07-08T10:{seq:02d}:00+00:00"
            metadata = {"status_code": 200, "model": "gpt-4"}
            entry_hash_org = _make_entry_hash(
                agent_id=TEST_AGENT_ID,
                endpoint="/v1/chat/completions",
                method="POST",
                decision="allow",
                cost_estimate_usd=None,
                latency_ms=50,
                request_metadata=metadata,
                created_at=created_at,
                prev_hash=prev_hash_org,
                key=key.encode("utf-8"),
            )
            entries.append(
                {
                    "id": seq,
                    "agent_id": TEST_AGENT_ID,
                    "endpoint": "/v1/chat/completions",
                    "method": "POST",
                    "decision": "allow",
                    "cost_estimate_usd": None,
                    "latency_ms": 50,
                    "request_metadata": metadata,
                    "created_at": created_at,
                    "prev_hash_org": prev_hash_org,
                    "entry_hash_org": entry_hash_org,
                    "org_chain_seq": seq,
                    "key_fingerprint": _fp(key),
                    "entry_hash": entry_hash_org,
                    "prev_hash": prev_hash_org,
                }
            )
            prev_hash_org = entry_hash_org
            seq += 1
    return entries


class TestKeyEpochVerification(unittest.TestCase):
    """Multi-key-epoch chains: coverage reporting vs. tamper detection."""

    def test_all_epochs_covered_with_extra_key(self):
        """Holding both epoch keys (env + --key) verifies every entry."""
        entries = _build_epoch_org_chain([(2, KEY_A), (3, KEY_B)])
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path, "--key", KEY_A], env_key=KEY_B)
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("5/5", out)
            self.assertNotIn("partial key coverage", out)
        finally:
            os.unlink(path)

    def test_uncovered_epoch_reported_as_partial_not_tampered(self):
        """Entries from an epoch we don't hold → partial coverage, exit 0."""
        entries = _build_epoch_org_chain([(2, KEY_A), (3, KEY_B)])
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path], env_key=KEY_B)
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("partial key coverage", out)
            self.assertIn("3/5", out)
            self.assertIn("earlier key epoch", out)
            self.assertIn(_fp(KEY_A), out)
            self.assertNotIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_uncovered_epoch_json_result(self):
        entries = _build_epoch_org_chain([(2, KEY_A), (3, KEY_B)])
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--json", "chain", path], env_key=KEY_B)
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["result"], "valid_partial_coverage")
            self.assertEqual(result["details"]["entries_verified"], 3)
            self.assertEqual(result["details"]["entries_not_covered_by_keys"], 2)
            self.assertEqual(result["details"]["uncovered_key_epochs"], {_fp(KEY_A): 2})
        finally:
            os.unlink(path)

    def test_sequence_gap_still_detected_in_uncovered_epoch(self):
        """Structural checks run on every entry — even uncovered epochs."""
        entries = _build_epoch_org_chain([(3, KEY_A), (2, KEY_B)])
        del entries[1]  # delete a KEY_A-epoch row we don't hold the key for
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path], env_key=KEY_B)
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("sequence gap", out)
        finally:
            os.unlink(path)

    def test_tamper_in_held_epoch_detected(self):
        """A fingerprint we hold that fails to recompute is tampering."""
        entries = _build_epoch_org_chain([(2, KEY_A), (3, KEY_B)])
        entries[3]["endpoint"] = "/v1/tampered"  # KEY_B epoch, key held
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path], env_key=KEY_B)
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_zero_coverage_is_not_a_pass(self):
        """A key matching NO epoch verifies nothing — must not read as INTACT.

        Guards against a typo'd key (or a totally foreign key) exiting 0
        just because every entry got classified as an uncovered epoch."""
        entries = _build_epoch_org_chain([(2, KEY_A), (3, KEY_B)])
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path], env_key="typo-key")
            self.assertEqual(code, 1)
            self.assertIn("NOT VERIFIED", out)
            self.assertIn("no key coverage", out)
            self.assertIn("KEY MISMATCH", out)
            self.assertNotIn("CHAIN INTACT", out)
            self.assertNotIn("CHAIN BROKEN", out)  # explicitly not a tamper verdict
        finally:
            os.unlink(path)

    def test_zero_coverage_json_result(self):
        entries = _build_epoch_org_chain([(3, KEY_A)])
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--json", "chain", path], env_key="typo-key")
            self.assertEqual(code, 1)
            result = json.loads(out)
            self.assertEqual(result["result"], "no_key_coverage")
            self.assertEqual(result["details"]["entries_verified"], 0)
            self.assertEqual(result["details"]["entries_not_covered_by_keys"], 3)
        finally:
            os.unlink(path)

    def test_wrong_key_hint_on_legacy_export(self):
        """Fingerprint-less export + wrong key → key-mismatch hint, not just BROKEN."""
        entries = _build_org_chain(4)  # hashed under TEST_HMAC_KEY, no fingerprints
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path], env_key="the-wrong-key")
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("KEY MISMATCH", out)
            self.assertIn("0/4", out)
        finally:
            os.unlink(path)

    def test_legacy_export_verifies_via_extra_key(self):
        """--key also rescues fingerprint-less exports (try-all-keys)."""
        entries = _build_org_chain(3)
        path = _write_json(entries)
        try:
            code, out, _ = _run_cmd(
                ["--no-color", "chain", path, "--key", TEST_HMAC_KEY],
                env_key="some-newer-key",
            )
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
        finally:
            os.unlink(path)

    def test_report_key_mismatch_hint(self):
        """Report signed under another epoch → explicit key-mismatch note."""
        report = _build_report()
        report["verification_key_fingerprint"] = _fp("another-orgs-key")
        path = _write_json(report)
        try:
            code, out, _ = _run_cmd(["--no-color", "report", path], env_key="the-wrong-key")
            self.assertEqual(code, 1)
            self.assertIn("INVALID", out)
            self.assertIn("KEY MISMATCH", out)
            self.assertIn(_fp("another-orgs-key"), out)
        finally:
            os.unlink(path)

    def test_report_valid_with_extra_key(self):
        """A retired key passed via --key can still validate the report."""
        report = _build_report()
        path = _write_json(report)
        try:
            code, out, _ = _run_cmd(
                ["--no-color", "report", path, "--key", TEST_HMAC_KEY],
                env_key="some-newer-key",
            )
            self.assertEqual(code, 0)
            self.assertIn("VALID", out)
        finally:
            os.unlink(path)


@unittest.skipUnless(_have_cryptography(), "cryptography package not installed")
class TestInclusionProofVerification(unittest.TestCase):
    """`inclusion-proof` end to end: a signed checkpoint over a 4-leaf tree and
    RFC 6962 audit paths computed independently of the CLI."""

    CURVE = "SECP256R1"

    @classmethod
    def setUpClass(cls) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        private_key = ec.generate_private_key(getattr(ec, cls.CURVE)())
        cls._signer = staticmethod(_local_ecdsa_signer(private_key))
        fd, cls._pem = tempfile.mkstemp(suffix=".pem")
        with os.fdopen(fd, "wb") as f:
            f.write(
                private_key.public_key().public_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            )

    @classmethod
    def tearDownClass(cls) -> None:
        os.unlink(cls._pem)

    def _export(self, schema_version: int = 1):
        leaves = [e["entry_hash"] for e in _build_org_chain(4)]
        root = _merkle_root(leaves)
        checkpoints = [
            {
                "merkle_root": root,
                "envelope": _checkpoint_envelope(
                    root, 4, 1, 4, signer=self._signer, schema_version=schema_version
                ),
            }
        ]
        proofs = {
            "proofs": [
                {
                    "audit_id": i + 1,
                    "entry_hash": leaf,
                    "index": i,
                    "tree_size": 4,
                    "merkle_root": root,
                    "proof": _audit_path(i, leaves),
                }
                for i, leaf in enumerate(leaves)
            ],
            "pending": [],
        }
        return checkpoints, proofs

    def _run(self, checkpoints, proofs):
        cp_path, proofs_path = _write_json(checkpoints), _write_json(proofs)
        try:
            return _run_cmd(
                [
                    "--no-color",
                    "inclusion-proof",
                    "--checkpoints",
                    cp_path,
                    "--proofs",
                    proofs_path,
                    "--pubkey",
                    self._pem,
                ]
            )
        finally:
            os.unlink(cp_path)
            os.unlink(proofs_path)

    def test_valid_proofs_verify(self):
        code, out, _ = self._run(*self._export())
        self.assertEqual(code, 0, out)
        self.assertIn("INCLUSION VERIFIED", out)

    def test_unknown_checkpoint_schema_version_rejected(self):
        code, out, _ = self._run(*self._export(schema_version=2))
        self.assertEqual(code, 1)
        self.assertIn("unsupported checkpoint schema_version 2", out)
        self.assertIn("INCLUSION NOT VERIFIED", out)

    def test_tree_size_must_match_signed_checkpoint(self):
        """For index 0 of a 4-leaf tree, the same audit path also satisfies the
        RFC 6962 check with tree_size 3, so the unsigned field could lie and
        still verify. It must equal the size the checkpoint signed."""
        checkpoints, proofs = self._export()
        proofs["proofs"] = proofs["proofs"][:1]
        proofs["proofs"][0]["tree_size"] = 3
        self.assertTrue(
            cli._merkle_verify_inclusion(
                bytes.fromhex(proofs["proofs"][0]["entry_hash"]),
                0,
                3,
                [bytes.fromhex(h) for h in proofs["proofs"][0]["proof"]],
                bytes.fromhex(proofs["proofs"][0]["merkle_root"]),
            )
        )
        code, out, _ = self._run(checkpoints, proofs)
        self.assertEqual(code, 1)
        self.assertIn("tree_size differs from the signed checkpoint", out)


class TestAttestationVerificationP384(TestAttestationVerification):
    """Every attestation case again, signed with P-384 / SHA-384."""

    CURVE, CRV, ALG, COORD_BYTES = "SECP384R1", "P-384", "ES384", 48


class TestInclusionProofVerificationP384(TestInclusionProofVerification):
    """Every inclusion-proof case again, over a P-384 checkpoint."""

    CURVE = "SECP384R1"


@unittest.skipUnless(_have_cryptography(), "cryptography package not installed")
class TestSupportedCurves(unittest.TestCase):
    """What the verifier refuses: other curves, and a curve with the wrong digest."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _attest(self, curve: str, digest: str, *, crv: str | None = None) -> tuple[int, str, str]:
        """Sign an attestation with curve/digest and verify it, by JWKS if ``crv`` is given."""
        import uuid
        from datetime import datetime, timezone

        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        key = ec.generate_private_key(getattr(ec, curve)())
        now = datetime.now(timezone.utc)
        payload = _AttestationPayloadV1(
            session_id=uuid.uuid4(),
            org_id=uuid.uuid4(),
            evidence_chain_hash="ab" * 32,
            first_audit_id=1,
            last_audit_id=2,
            event_count=2,
            session_start=now,
            session_end=now,
            signed_at=now,
            signer_key_id="k1",
        )
        algorithm = ec.ECDSA(getattr(hashes, digest)())
        envelope = _sign_payload(payload, lambda message: key.sign(message, algorithm))
        path = os.path.join(self._tmp.name, "envelope.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(envelope, f)
        key_path = os.path.join(self._tmp.name, "key")
        if crv is None:
            flag = "--pubkey"
            data = key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        else:
            flag = "--jwks"
            nums, size = key.public_key().public_numbers(), (key.curve.key_size + 7) // 8
            x, y = (
                base64.urlsafe_b64encode(n.to_bytes(size, "big")).rstrip(b"=").decode()
                for n in (nums.x, nums.y)
            )
            jwk = {"kty": "EC", "crv": crv, "x": x, "y": y, "kid": "k1"}
            data = json.dumps({"keys": [jwk]}).encode()
        with open(key_path, "wb") as f:
            f.write(data)
        return _run_cmd(["--no-color", "attestation", path, flag, key_path])

    def test_control_both_curves_verify(self):
        for args in (("SECP256R1", "SHA256", "P-256"), ("SECP384R1", "SHA384", "P-384")):
            curve, digest, crv = args
            self.assertEqual(self._attest(curve, digest)[0], 0, args)
            self.assertEqual(self._attest(curve, digest, crv=crv)[0], 0, args)

    def test_curve_with_the_other_digest_is_invalid(self):
        for curve, digest in (("SECP384R1", "SHA256"), ("SECP256R1", "SHA384")):
            code, out, _ = self._attest(curve, digest)
            self.assertEqual(code, 1)
            self.assertIn("INVALID", out)

    def test_other_curve_is_refused(self):
        code, _, err = self._attest("SECP521R1", "SHA512")
        self.assertEqual(code, 2)
        self.assertIn("not an EC P-256 or P-384 key", err)
        code, _, err = self._attest("SECP521R1", "SHA512", crv="P-521")
        self.assertEqual(code, 1)
        self.assertIn("not an EC P-256 or P-384 key", err)


if __name__ == "__main__":
    unittest.main()


# ── Test: Agent-scoped slice verification (scope-aware per-org chain) ──


def _agent_slice_report(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Wrap entries in a report envelope declaring agent scope."""
    return {
        "report_id": "fr-agent-slice-test",
        "scope": {"type": "agent", "agent_id": TEST_AGENT_ID, "org_id": "org-test"},
        "events": entries,
    }


class TestAgentScopedSliceVerification(unittest.TestCase):
    """Agent-scoped exports are sparse slices of the org chain: sequence
    gaps are re-anchored (other agents own those rows), per-row hashes and
    intra-run linkage still verify, and tampering is still caught."""

    def _sparse_slice(self) -> list[dict[str, Any]]:
        # One org chain of 8 rows; the "agent" owns seq 1-3 and 6-8.
        full = _build_org_chain(8)
        return full[0:3] + full[5:8]

    def test_agent_slice_with_gap_verifies(self):
        path = _write_json(_agent_slice_report(self._sparse_slice()))
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("Agent slice", out)
            self.assertIn("re-anchored", out)
        finally:
            os.unlink(path)

    def test_agent_slice_json_mode_and_gap_count(self):
        path = _write_json(_agent_slice_report(self._sparse_slice()))
        try:
            code, out, _ = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(result["details"]["mode"], "per-org-agent-slice")
            self.assertEqual(result["details"]["gaps_reanchored"], 1)
            self.assertEqual(result["details"]["entries_verified"], 6)
        finally:
            os.unlink(path)

    def test_agent_slice_tamper_after_gap_detected(self):
        entries = self._sparse_slice()
        entries[4]["request_metadata"] = {"status_code": 200, "model": "tampered"}
        path = _write_json(_agent_slice_report(entries))
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
            self.assertIn("hash mismatch", out)
        finally:
            os.unlink(path)

    def test_agent_slice_intra_run_linkage_still_enforced(self):
        # Break the prev linkage between two CONSECUTIVE-seq rows — the
        # relaxed gap rule must not relax adjacent linkage.
        entries = self._sparse_slice()
        entries[1]["prev_hash_org"] = "e" * 64
        path = _write_json(_agent_slice_report(entries))
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("CHAIN BROKEN", out)
        finally:
            os.unlink(path)

    def test_org_scope_report_gap_still_breaks(self):
        # Same sparse slice, but the report claims ORG scope → the gap is
        # treated as a deletion, exactly as before.
        report = _agent_slice_report(self._sparse_slice())
        report["scope"] = {"type": "org", "org_id": "org-test"}
        path = _write_json(report)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("sequence gap", out)
        finally:
            os.unlink(path)


class TestIncidentScopedSliceVerification(unittest.TestCase):
    """Incident-scoped exports are sparse slices too (export-bundle-format.md
    7.1 step 6): a gap is unrelated activity, not a deletion. Before 1.6.0 a
    gap in one read as CHAIN BROKEN."""

    def _report(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        report = _agent_slice_report(entries)
        report["scope"] = {"type": "incident", "incident_id": "inc-7", "org_id": "org-test"}
        return report

    def _sparse_slice(self) -> list[dict[str, Any]]:
        full = _build_org_chain(8)
        return full[0:3] + full[5:8]

    def test_incident_slice_with_gap_verifies(self):
        path = _write_json(self._report(self._sparse_slice()))
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 0)
            self.assertIn("CHAIN INTACT", out)
            self.assertIn("Incident slice", out)
            self.assertIn("other activity owns those rows", out)
            code, out, _ = _run_cmd(["--json", "chain", path])
            self.assertEqual(code, 0)
            details = json.loads(out)["details"]
            self.assertEqual(details["mode"], "per-org-incident-slice")
            self.assertEqual(details["gaps_reanchored"], 1)
            self.assertEqual(details["entries_verified"], 6)
        finally:
            os.unlink(path)

    def test_incident_slice_tamper_after_gap_detected(self):
        entries = self._sparse_slice()
        entries[4]["request_metadata"] = {"status_code": 200, "model": "tampered"}
        path = _write_json(self._report(entries))
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("hash mismatch", out)
        finally:
            os.unlink(path)

    def test_agent_slice_wording_unchanged(self):
        path = _write_json(_agent_slice_report(self._sparse_slice()))
        try:
            _, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertIn("Agent slice", out)
            self.assertIn("other agents own those rows", out)
        finally:
            os.unlink(path)


# --- Retention tombstones: gap accounting in the per-org walk ---


def _leaf_hash(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _merkle_root(leaves_hex: list[str]) -> str:
    """Independent RFC 6962 MTH over entry hashes, so the test does not lean
    on the implementation it checks."""
    hashes = [_leaf_hash(bytes.fromhex(h)) for h in leaves_hex]

    def root(values: list[bytes]) -> bytes:
        if len(values) == 1:
            return values[0]
        k = 1
        while k * 2 < len(values):
            k *= 2
        return _node_hash(root(values[:k]), root(values[k:]))

    return root(hashes).hex()


def _audit_path(index: int, leaves_hex: list[str]) -> list[str]:
    """RFC 6962 section 2.1.1 PATH(m, D[n]), independent of the CLI's code."""
    if len(leaves_hex) == 1:
        return []
    k = 1
    while k * 2 < len(leaves_hex):
        k *= 2
    if index < k:
        return [*_audit_path(index, leaves_hex[:k]), _merkle_root(leaves_hex[k:])]
    return [*_audit_path(index - k, leaves_hex[k:]), _merkle_root(leaves_hex[:k])]


_CHECKPOINT_PAYLOAD_TYPE = "application/vnd.ai-identity.anchor-checkpoint+json"
_TOMBSTONES_FORMAT = "ai-identity-retention-tombstones/v1"
_TOMB_ORG_ID = "f1e2d3c4-b5a6-4798-8877-66554433abcd"


def _checkpoint_envelope(
    root: str, tree_size: int, first_id: int, last_id: int, signer=None, schema_version: int = 1
):
    """A checkpoint DSSE envelope over ``root``; signed when ``signer`` is given,
    otherwise a placeholder signature (structural checks only)."""
    payload = {
        "schema_version": schema_version,
        "org_id": _TOMB_ORG_ID,
        "tree_size": tree_size,
        "merkle_root": root,
        "first_audit_id": first_id,
        "last_audit_id": last_id,
        "signed_at": "2026-09-15T02:00:00Z",
        "signer_key_id": "local:test",
    }
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    sig = signer(_pae(_CHECKPOINT_PAYLOAD_TYPE, payload_bytes)) if signer is not None else b"sig"
    return {
        "payloadType": _CHECKPOINT_PAYLOAD_TYPE,
        "payload": base64.b64encode(payload_bytes).decode("ascii"),
        "signatures": [{"keyid": "local:test", "sig": base64.b64encode(sig).decode("ascii")}],
    }


def _pruned_export(count: int = 6, prune: tuple[int, ...] = (3,), signer=None):
    """An org-scope report with the given sequences pruned, plus the matching
    retention/tombstones.json document. Returns (report, tombstones_doc)."""
    full = _build_org_chain(count)
    root = _merkle_root([e["entry_hash"] for e in full])
    envelope = _checkpoint_envelope(root, count, full[0]["id"], full[-1]["id"], signer=signer)
    receipt_id = "5d0e1f2a-0000-4000-8000-000000000001"
    tombstones = []
    for e in full:
        if e["org_chain_seq"] in prune:
            tombstones.append(
                {
                    "audit_id": e["id"],
                    "org_chain_seq": e["org_chain_seq"],
                    "entry_hash": e["entry_hash"],
                    "entry_hash_org": e["entry_hash_org"],
                    "checkpoint_id": "9c1e0000-0000-4000-8000-000000000001",
                    "merkle_root": root,
                    "event_id": receipt_id,
                    "policy_version_id": "7d0b0000-0000-4000-8000-000000000001",
                    "rule_id": "r_catchall",
                    "reason": "retention_elapsed",
                    "pruned_at": "2026-09-15T02:45:00+00:00",
                }
            )
    doc = {
        "format": _TOMBSTONES_FORMAT,
        "org_id": _TOMB_ORG_ID,
        "range": {"first_audit_id": full[0]["id"], "last_audit_id": full[-1]["id"]},
        "tombstones": tombstones,
        "receipts": [
            {
                "id": receipt_id,
                "event_type": "tombstone",
                "payload": {"count": len(tombstones), "merkle_root": root},
                "created_by": "system:retention-reaper",
                "created_at": "2026-09-15T02:45:00+00:00",
                "audit_log_id": full[-1]["id"] + 1,
            }
        ],
        "checkpoints": [
            {
                "merkle_root": root,
                "envelope": envelope,
                "audit_log_ids": [e["id"] for e in full],
                "leaves": [e["entry_hash"] for e in full],
                "mirror_commit": "3f9a" * 10,
            }
        ],
    }
    survivors = [e for e in full if e["org_chain_seq"] not in prune]
    report = _build_report(survivors)
    report["scope"] = {"type": "org", "org_id": _TOMB_ORG_ID}
    return report, doc


class TestTombstoneGapAccounting(unittest.TestCase):
    """--tombstones: a sequence gap covered by valid receipts is retention,
    not tampering; everything short of that stays a broken chain."""

    def _run(self, report, doc, *extra):
        report_path = _write_json(report)
        doc_path = _write_json(doc)
        try:
            return _run_cmd(["--no-color", "chain", report_path, "--tombstones", doc_path, *extra])
        finally:
            os.unlink(report_path)
            os.unlink(doc_path)

    def _run_json(self, report, doc, *extra):
        report_path = _write_json(report)
        doc_path = _write_json(doc)
        try:
            code, out, err = _run_cmd(
                ["--json", "chain", report_path, "--tombstones", doc_path, *extra]
            )
            return code, json.loads(out) if out.strip().startswith("{") else None, err
        finally:
            os.unlink(report_path)
            os.unlink(doc_path)

    def test_gap_without_flag_still_breaks(self):
        report, _doc = _pruned_export()
        path = _write_json(report)
        try:
            code, out, _ = _run_cmd(["--no-color", "chain", path])
            self.assertEqual(code, 1)
            self.assertIn("sequence gap", out)
        finally:
            os.unlink(path)

    def test_gap_covered_by_tombstones_is_intact(self):
        report, doc = _pruned_export()
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 0, out)
        self.assertIn("CHAIN INTACT", out)
        self.assertIn("Pruned rows:  1 accounted for by retention tombstones", out)
        self.assertIn("signatures not verified", out)

        code, result, _ = self._run_json(report, doc)
        self.assertEqual(code, 0)
        self.assertEqual(result["result"], "valid")
        self.assertEqual(result["details"]["tombstoned_entries"], 1)
        self.assertEqual(result["details"]["entries_verified"], 5)
        self.assertFalse(result["details"]["tombstone_checkpoint_signatures_verified"])

    def test_multi_row_gap_and_two_gaps(self):
        report, doc = _pruned_export(count=8, prune=(2, 3, 6))
        code, result, _ = self._run_json(report, doc)
        self.assertEqual(code, 0)
        self.assertEqual(result["details"]["tombstoned_entries"], 3)
        self.assertEqual(result["details"]["entries_verified"], 5)

    def test_missing_tombstone_in_gap_breaks(self):
        report, doc = _pruned_export(count=6, prune=(2, 3))
        doc["tombstones"] = [t for t in doc["tombstones"] if t["org_chain_seq"] != 2]
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("CHAIN BROKEN", out)
        self.assertIn("seq 2 has no retention tombstone", out)

    def test_leaf_mismatch_breaks(self):
        report, doc = _pruned_export()
        doc["tombstones"][0]["entry_hash"] = "0" * 64
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("entry_hash does not match checkpoint", out)

    def test_tampered_leaves_do_not_hash_to_root(self):
        report, doc = _pruned_export()
        doc["checkpoints"][0]["leaves"][0] = "1" * 64
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("leaves do not hash to its stated merkle_root", out)

    def test_unchained_receipt_breaks(self):
        report, doc = _pruned_export()
        doc["receipts"][0]["audit_log_id"] = None
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("receipt event", out)
        self.assertIn("not chained", out)

    def test_unknown_checkpoint_breaks(self):
        report, doc = _pruned_export()
        doc["checkpoints"] = []
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("which the tombstones file does not carry", out)

    def test_wrong_entry_hash_org_fails_at_the_bridge(self):
        """A tombstone that passes every leaf check but carries a wrong
        entry_hash_org cannot link the next surviving row."""
        report, doc = _pruned_export()
        doc["tombstones"][0]["entry_hash_org"] = "a" * 64
        code, out, _ = self._run(report, doc)
        self.assertEqual(code, 1)
        self.assertIn("prev_hash_org mismatch", out)

    def test_malformed_file_is_usage_error(self):
        report, _doc = _pruned_export()
        code, _out, err = self._run(report, {"format": "something-else"})
        self.assertEqual(code, 2)
        self.assertIn("not a ai-identity-retention-tombstones/v1 file", err)

    def test_org_mismatch_is_usage_error(self):
        report, doc = _pruned_export()
        doc["org_id"] = "00000000-0000-4000-8000-00000000dead"
        code, _out, err = self._run(report, doc)
        self.assertEqual(code, 2)
        self.assertIn("scope is org", err)

    def test_agent_scope_ignores_tombstones(self):
        report, doc = _pruned_export()
        report["scope"] = {"type": "agent", "agent_id": TEST_AGENT_ID, "org_id": _TOMB_ORG_ID}
        code, result, _ = self._run_json(report, doc)
        self.assertEqual(code, 0)
        self.assertEqual(result["details"]["mode"], "per-org-agent-slice")
        self.assertEqual(result["details"]["tombstoned_entries"], 0)
        self.assertEqual(result["details"]["gaps_reanchored"], 1)


@unittest.skipUnless(_have_cryptography(), "cryptography package not installed")
class TestTombstoneCheckpointSignatures(unittest.TestCase):
    """--tombstones with --jwks/--pubkey also verifies the cited checkpoints."""

    @classmethod
    def setUpClass(cls) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        cls._private_key = ec.generate_private_key(ec.SECP256R1())
        cls._pub_pem = cls._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        cls._signer = staticmethod(_local_ecdsa_signer(cls._private_key))

    def _write_pem(self, pem_bytes: bytes) -> str:
        fd, path = tempfile.mkstemp(suffix=".pem")
        with os.fdopen(fd, "wb") as f:
            f.write(pem_bytes)
        return path

    def _run(self, report, doc, *extra):
        report_path = _write_json(report)
        doc_path = _write_json(doc)
        try:
            return _run_cmd(["--json", "chain", report_path, "--tombstones", doc_path, *extra])
        finally:
            os.unlink(report_path)
            os.unlink(doc_path)

    def test_signed_checkpoint_verifies(self):
        report, doc = _pruned_export(signer=self._signer)
        pem = self._write_pem(self._pub_pem)
        try:
            code, out, _ = self._run(report, doc, "--pubkey", pem)
            self.assertEqual(code, 0, out)
            result = json.loads(out)
            self.assertEqual(result["details"]["tombstoned_entries"], 1)
            self.assertTrue(result["details"]["tombstone_checkpoint_signatures_verified"])
        finally:
            os.unlink(pem)

    def test_wrong_key_breaks(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        report, doc = _pruned_export(signer=self._signer)
        other = ec.generate_private_key(ec.SECP256R1()).public_key()
        pem = self._write_pem(
            other.public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        try:
            code, out, _ = self._run(report, doc, "--pubkey", pem)
            self.assertEqual(code, 1)
            self.assertIn("signature invalid", out)
        finally:
            os.unlink(pem)

    def test_unknown_checkpoint_schema_version_breaks(self):
        report, doc = _pruned_export(signer=self._signer)
        cp = doc["checkpoints"][0]
        cp["envelope"] = _checkpoint_envelope(
            cp["merkle_root"], 6, 1, 6, signer=self._signer, schema_version=2
        )
        pem = self._write_pem(self._pub_pem)
        try:
            code, out, _ = self._run(report, doc, "--pubkey", pem)
            self.assertEqual(code, 1)
            self.assertIn("unsupported checkpoint schema_version 2", out)
        finally:
            os.unlink(pem)

    def test_signed_root_must_match_cited_root(self):
        """The envelope signs a different root than the one the tombstone
        cites: a valid signature over the wrong thing is still a failure."""
        report, doc = _pruned_export(signer=self._signer)
        cp = doc["checkpoints"][0]
        cp["envelope"] = _checkpoint_envelope("ab" * 32, 6, 1, 6, signer=self._signer)
        pem = self._write_pem(self._pub_pem)
        try:
            code, out, _ = self._run(report, doc, "--pubkey", pem)
            self.assertEqual(code, 1)
            self.assertIn("signed root does not match", out)
        finally:
            os.unlink(pem)
