#!/usr/bin/env python3
"""Build the Case File bundle that landing-page/ renders at /console.

The console reads a real bundle, so this script builds one with the same helpers
the verifier's own test suite uses (cli/test_verify.py), signs it with a fresh
in-memory P-256 key, verifies it with cli/ai_identity_verify.py, and writes the
members the console imports plus the verifier's JSON output.

The bundle exercises every state the format can express, in a timeline that is
internally consistent:

- audit ids 1 to 12 on one org chain
- one signed Merkle checkpoint over ids 1 to 10 (tree_size 10), signed after
  row 10 was written
- id 5 pruned by retention after that checkpoint, bridged by a tombstone that
  cites it
- ids 11 and 12 written after the checkpoint, so no checkpoint covers them yet:
  they are `pending`, as docs/forensics/export-bundle-format.md defines the word

Usage (from the repository root):

    python scripts/build_console_fixture.py

Requires the `cryptography` package. The HMAC key is the verifier suite's public
test key (TEST_HMAC_KEY), so Tier K can be re-run by anyone; nothing here is a
production secret.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "cli"))

import ai_identity_verify as cli  # noqa: E402
from test_verify import (  # noqa: E402
    _CHECKPOINT_PAYLOAD_TYPE,
    _TOMB_ORG_ID,
    _TOMBSTONES_FORMAT,
    TEST_AGENT_ID,
    TEST_HMAC_KEY,
    _audit_path,
    _local_ecdsa_signer,
    _make_entry_hash,
    _make_report_signature,
    _merkle_root,
    _pae,
    _run_cmd,
)

OUT = ROOT / "landing-page" / "src" / "data" / "console-fixture"

KID = "local:test"
COUNT = 12
ANCHORED_THROUGH = 10  # the checkpoint covers ids 1..10
PRUNED = (5,)
REPORT_ID = "fr-f1e2d3c4-20260929"
GENERATED_AT = "2026-09-29T15:04:11Z"
REPORT_GENERATED_AT = "2026-09-29T15:03:58+00:00"
CHECKPOINT_SIGNED_AT = "2026-06-14T11:00:00Z"
CHECKPOINT_ID = "9c1e0000-0000-4000-8000-000000000001"
RECEIPT_ID = "5d0e1f2a-0000-4000-8000-000000000001"
PRUNED_AT = "2026-09-15T02:45:00+00:00"

REPORT = "case-file-f1e2d3c4-2026-09-29.json"
CHECKPOINTS = "evidence-anchor/checkpoints.json"
PROOFS = "evidence-anchor/inclusion-proofs.json"
TOMBSTONES = "retention/tombstones.json"
MANIFEST_TYPE = "application/vnd.ai-identity.case-file-manifest+json"

# Members the manifest inventories but the console does not import. Their bytes
# are fixed so the digests on screen are reproducible; test_console_fixture.py
# rebuilds the archive from them.
PLACEHOLDERS: dict[str, bytes] = {
    "ai_identity_verify.py": b"# embedded verifier\n",
    "verify.command": b"#!/bin/sh\n",
    "README.md": b"# Case File\n",
}

ROLES = {
    REPORT: "report",
    "ai_identity_verify.py": "verifier",
    "verify.command": "runner",
    "README.md": "readme",
    CHECKPOINTS: "checkpoints",
    PROOFS: "proofs",
    TOMBSTONES: "tombstones",
}


def _created_at(audit_id: int) -> str:
    """Rows 1..10 precede the checkpoint; rows 11..12 follow it."""
    if audit_id <= ANCHORED_THROUGH:
        return f"2026-06-14T10:{audit_id:02d}:00+00:00"
    return f"2026-09-29T14:{40 + audit_id:02d}:00+00:00"


def _org_chain() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    prev = "GENESIS"
    for audit_id in range(1, COUNT + 1):
        cost = round(0.001 * audit_id, 6) if audit_id % 2 else None
        latency = 50 + audit_id * 10
        metadata = {"status_code": 200, "model": "gpt-4"}
        created_at = _created_at(audit_id)
        entry_hash = _make_entry_hash(
            agent_id=TEST_AGENT_ID,
            endpoint="/v1/chat/completions",
            method="POST",
            decision="allow",
            cost_estimate_usd=cost,
            latency_ms=latency,
            request_metadata=metadata,
            created_at=created_at,
            prev_hash=prev,
        )
        entries.append(
            {
                "id": audit_id,
                "agent_id": TEST_AGENT_ID,
                "endpoint": "/v1/chat/completions",
                "method": "POST",
                "decision": "allow",
                "cost_estimate_usd": cost,
                "latency_ms": latency,
                "request_metadata": metadata,
                "created_at": created_at,
                "prev_hash_org": prev,
                "entry_hash_org": entry_hash,
                "org_chain_seq": audit_id,
                # The test factory writes both chains from one preimage; the console
                # says so on the Chain screen rather than implying independent keys.
                "entry_hash": entry_hash,
                "prev_hash": prev,
            }
        )
        prev = entry_hash
    return entries


def _envelope(payload_type: str, payload: dict[str, Any], signer: Any) -> dict[str, Any]:
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    sig = signer(_pae(payload_type, payload_bytes))
    return {
        "payloadType": payload_type,
        "payload": base64.b64encode(payload_bytes).decode("ascii"),
        "signatures": [{"keyid": KID, "sig": base64.b64encode(sig).decode("ascii")}],
    }


def _jwk(public_key: Any) -> dict[str, str]:
    nums = public_key.public_numbers()

    def b64(n: int) -> str:
        return base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()

    return {"kty": "EC", "crv": "P-256", "x": b64(nums.x), "y": b64(nums.y), "kid": KID}


def build() -> dict[str, bytes]:
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    signer = _local_ecdsa_signer(private_key)

    full = _org_chain()
    covered = [e for e in full if e["id"] <= ANCHORED_THROUGH]
    leaves = [e["entry_hash"] for e in covered]
    root = _merkle_root(leaves)
    checkpoint = _envelope(
        _CHECKPOINT_PAYLOAD_TYPE,
        {
            "schema_version": 1,
            "org_id": _TOMB_ORG_ID,
            "tree_size": len(leaves),
            "merkle_root": root,
            "first_audit_id": covered[0]["id"],
            "last_audit_id": covered[-1]["id"],
            "signed_at": CHECKPOINT_SIGNED_AT,
            "signer_key_id": KID,
        },
        signer,
    )

    tombstones = [
        {
            "audit_id": e["id"],
            "org_chain_seq": e["org_chain_seq"],
            "entry_hash": e["entry_hash"],
            "entry_hash_org": e["entry_hash_org"],
            "checkpoint_id": CHECKPOINT_ID,
            "merkle_root": root,
            "event_id": RECEIPT_ID,
            "policy_version_id": "7d0b0000-0000-4000-8000-000000000001",
            "rule_id": "r_catchall",
            "reason": "retention_elapsed",
            "pruned_at": PRUNED_AT,
        }
        for e in full
        if e["id"] in PRUNED
    ]
    tombstone_doc = {
        "format": _TOMBSTONES_FORMAT,
        "org_id": _TOMB_ORG_ID,
        "range": {"first_audit_id": full[0]["id"], "last_audit_id": full[-1]["id"]},
        "tombstones": tombstones,
        "receipts": [
            {
                "id": RECEIPT_ID,
                "event_type": "tombstone",
                "payload": {"count": len(tombstones), "merkle_root": root},
                "created_by": "system:retention-reaper",
                "created_at": PRUNED_AT,
                "audit_log_id": full[-1]["id"] + 1,
            }
        ],
        "checkpoints": [
            {
                "merkle_root": root,
                "envelope": checkpoint,
                "audit_log_ids": [e["id"] for e in covered],
                "leaves": leaves,
                "mirror_commit": "3f9a" * 10,
            }
        ],
    }

    survivors = [e for e in full if e["id"] not in PRUNED]
    report = {
        "report_id": REPORT_ID,
        "generated_at": REPORT_GENERATED_AT,
        "events": survivors,
        "chain_verification": {
            "valid": True,
            "chain_valid": True,
            "total_entries": len(survivors),
            "entries_verified": len(survivors),
            "message": "Chain integrity verified",
        },
        "report_signature": _make_report_signature(
            report_id=REPORT_ID,
            generated_at=REPORT_GENERATED_AT,
            total_entries=len(survivors),
            entries_verified=len(survivors),
        ),
        "scope": {"type": "org", "org_id": _TOMB_ORG_ID},
    }

    proofs = {
        "proofs": [
            {
                "audit_id": e["id"],
                "entry_hash": e["entry_hash"],
                "index": e["id"] - 1,
                "tree_size": len(leaves),
                "merkle_root": root,
                "proof": _audit_path(e["id"] - 1, leaves),
            }
            for e in survivors
            if e["id"] <= ANCHORED_THROUGH
        ],
        "pending": [e["id"] for e in survivors if e["id"] > ANCHORED_THROUGH],
    }

    parts: dict[str, Any] = {
        REPORT: report,
        CHECKPOINTS: [{"merkle_root": root, "envelope": checkpoint}],
        PROOFS: proofs,
        TOMBSTONES: tombstone_doc,
    }
    files = {path: json.dumps(value).encode() for path, value in parts.items()}
    files.update(PLACEHOLDERS)

    ids = [e["id"] for e in survivors]
    manifest = {
        "schema_version": 1,
        "format": "ai-identity-case-file/v1",
        "bundle_id": "b-0001",
        "generated_at": GENERATED_AT,
        "generator": "scripts/build_console_fixture.py",
        "signer_key_id": KID,
        "org_id": _TOMB_ORG_ID,
        "scope": report["scope"],
        # The range is the signed audit-id span the case file covers, pruned ids
        # included: that is what lets a verifier see the gap at id 5.
        "range": {"first_audit_id": full[0]["id"], "last_audit_id": full[-1]["id"]},
        "counts": {
            "events": len(ids),
            "anchored": len(proofs["proofs"]),
            "pending": len(proofs["pending"]),
            "tombstoned": len(tombstones),
        },
        "verifier_version": cli.__version__,
        "files": [
            {"path": p, "sha256": hashlib.sha256(b).hexdigest(), "role": ROLES[p]}
            for p, b in sorted(files.items())
        ],
    }
    files["manifest.json"] = json.dumps(_envelope(MANIFEST_TYPE, manifest, signer)).encode()
    files["jwks.json"] = json.dumps({"keys": [_jwk(private_key.public_key())]}).encode()
    return files


def verify(files: dict[str, bytes]) -> dict[str, Any]:
    """Zip the bundle members and run the CLI's `bundle` mode over them."""
    with tempfile.TemporaryDirectory() as tmp:
        jwks = os.path.join(tmp, "jwks.json")
        Path(jwks).write_bytes(files["jwks.json"])
        archive = os.path.join(tmp, "bundle.zip")
        with zipfile.ZipFile(archive, "w") as zf:
            for name in sorted(files):
                if name != "jwks.json":
                    zf.writestr(name, files[name])
        code, out, err = _run_cmd(
            ["--json", "bundle", archive, "--jwks", jwks], env_key=TEST_HMAC_KEY
        )
    return {"exit": code, "result": json.loads(out), "stderr": err}


def main() -> int:
    files = build()
    outcome = verify(files)
    if outcome["exit"] != 0 or outcome["result"].get("result") != "verified":
        print(json.dumps(outcome, indent=2), file=sys.stderr)
        print("bundle did not verify; nothing written", file=sys.stderr)
        return 1
    for name in (REPORT, CHECKPOINTS, PROOFS, TOMBSTONES, "manifest.json", "jwks.json"):
        target = OUT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[name])
    (OUT / "verify-result.json").write_text(json.dumps(outcome, indent=2) + "\n")
    tiers = outcome["result"]["tiers"]
    print(f"result: {outcome['result']['result']}")
    for name in ("P", "K", "W"):
        print(f"{name}: {tiers[name]['outcome']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
