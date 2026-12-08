#!/usr/bin/env python3
"""Build the Case File bundle that landing-page/ renders at /console.

The console reads a real bundle, so this script builds one with the same helpers
the verifier's own test suite uses (cli/test_verify.py), signs it with a fresh
in-memory P-256 key, verifies it with cli/ai_identity_verify.py, and writes the
members the console imports plus the verifier's JSON output.

The bundle exercises every state the format can express, in a timeline that is
internally consistent:

- audit ids 1 to 12 on one org chain, written by three agents, with allow and
  deny decisions shaped like the gateway's own audit rows (status code, policy
  version, the policy rule that fired)
- one signed Merkle checkpoint over ids 1 to 10 (tree_size 10), signed after
  row 10 was written
- id 5 pruned by retention after that checkpoint, bridged by a tombstone that
  cites it: it is the only row of a sandbox agent whose retention rule keeps
  allowed rows for 30 days
- ids 11 and 12 written after the checkpoint, so no checkpoint covers them yet:
  they are `pending`, as docs/forensics/export-bundle-format.md defines the word
- the last row, the one the homepage quotes, is a refused payment transfer

The signer key id is `local:<sha256 of the public key DER>`, the form the
platform's local signer uses (common/forensic/signer.py). It names the
throwaway key in jwks.json and nothing else: this is a sample, not a bundle
signed by the production KMS key, and it does not claim to be one.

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
    _TOMBSTONES_FORMAT,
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

ORG_ID = "7bf6316f-dd1f-42d8-9b47-96c3df243e09"
SUPPORT_AGENT = "11c432f7-5f09-4d97-91bb-712176a4d55e"
FINANCE_AGENT = "e4d467ca-62f0-4da9-8b54-64eb00f634d3"
SANDBOX_AGENT = "bde5902e-e29c-4dc8-b01a-f32f184edabf"
POLICY = {
    SUPPORT_AGENT: "a605352e-7e84-4deb-b974-22a38b576975",
    FINANCE_AGENT: "b8ff11f2-bd7b-401c-b940-70cc3be89605",
    SANDBOX_AGENT: "6f2d3d90-bbce-4c02-89d5-2b26165f4666",
}

COUNT = 12
ANCHORED_THROUGH = 10  # the checkpoint covers ids 1..10
PRUNED = (5,)
REPORT_ID = "fr-7bf6316f-202612041503"
BUNDLE_ID = "a8d7cc010c9246389201b631816bc110"
GENERATED_AT = "2026-12-04T15:04:11Z"
REPORT_GENERATED_AT = "2026-12-04T15:03:58+00:00"
CHECKPOINT_SIGNED_AT = "2026-11-03T11:00:00Z"
CHECKPOINT_ID = "a361e5b6-1873-4eb0-9b31-f55b4339b57e"
RECEIPT_ID = "dc5bf42b-e258-4159-8ae2-17e0e18077b8"
RETENTION_POLICY_ID = "70e4a661-126a-4e1d-a83f-f1034fd67737"
RETENTION_RULE_ID = "r_sandbox_allow_30d"
PRUNED_AT = "2026-12-03T02:45:00+00:00"
MIRROR_COMMIT = "750f7e6a7d1f7ab6baf0f952dc47c9beaae30bb1"

# (audit id, agent, method, endpoint, decision, latency_ms, policy rule that fired)
# The rule is the evaluator's own deny string (common/policy/eval.py on the
# platform); a deny row carries it as deny_rule_id next to deny_reason, and an
# allow row carries no rule, as the gateway writes them.
ROWS: tuple[tuple[int, str, str, str, str, int, str | None], ...] = (
    (1, SUPPORT_AGENT, "GET", "/v1/tickets/48213", "allow", 41, None),
    (2, SUPPORT_AGENT, "POST", "/v1/chat/completions", "allow", 164, None),
    (3, FINANCE_AGENT, "GET", "/v1/invoices", "allow", 58, None),
    (4, FINANCE_AGENT, "POST", "/v1/invoices/reconcile", "allow", 132, None),
    (5, SANDBOX_AGENT, "POST", "/v1/chat/completions", "allow", 151, None),
    (
        6,
        SUPPORT_AGENT,
        "DELETE",
        "/v1/tickets/48213",
        "deny",
        12,
        "allowed_methods:not_allowed:DELETE",
    ),
    (7, SUPPORT_AGENT, "POST", "/v1/tickets/48213/replies", "allow", 77, None),
    (8, FINANCE_AGENT, "GET", "/v1/invoices/INV-20931", "allow", 49, None),
    (
        9,
        FINANCE_AGENT,
        "POST",
        "/v1/payments/transfers",
        "deny",
        9,
        "denied_endpoints:/v1/payments/*",
    ),
    (10, SUPPORT_AGENT, "POST", "/v1/chat/completions", "allow", 188, None),
    (11, FINANCE_AGENT, "POST", "/v1/invoices/reconcile", "allow", 119, None),
    (
        12,
        FINANCE_AGENT,
        "POST",
        "/v1/payments/transfers",
        "deny",
        11,
        "denied_endpoints:/v1/payments/*",
    ),
)

REPORT = "case-file-7bf6316f-2026-12-04.json"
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
        minute = 7 + audit_id * 5
        return (
            f"2026-11-03T{9 + minute // 60:02d}:{minute % 60:02d}:{(audit_id * 13) % 60:02d}+00:00"
        )
    return f"2026-12-04T14:{20 + audit_id * 3:02d}:{(audit_id * 17) % 60:02d}+00:00"


def _metadata(agent_id: str, decision: str, rule: str | None) -> dict[str, Any]:
    """The request_metadata the gateway writes for a policy decision."""
    metadata: dict[str, Any] = {"caller_verified": True, "policy_version": POLICY[agent_id]}
    if decision == "deny":
        metadata["deny_rule_id"] = rule
        metadata["deny_reason"] = "policy_denied"
        metadata["status_code"] = 403
    else:
        metadata["status_code"] = 200
    return metadata


def _org_chain() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    prev = "GENESIS"
    assert [row[0] for row in ROWS] == list(range(1, COUNT + 1))
    for audit_id, agent_id, method, endpoint, decision, latency, rule in ROWS:
        cost = None
        metadata = _metadata(agent_id, decision, rule)
        created_at = _created_at(audit_id)
        entry_hash = _make_entry_hash(
            agent_id=agent_id,
            endpoint=endpoint,
            method=method,
            decision=decision,
            cost_estimate_usd=cost,
            latency_ms=latency,
            request_metadata=metadata,
            created_at=created_at,
            prev_hash=prev,
        )
        entries.append(
            {
                "id": audit_id,
                "agent_id": agent_id,
                "endpoint": endpoint,
                "method": method,
                "decision": decision,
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


def _key_id(public_key: Any) -> str:
    """`local:` plus the SHA-256 of the SubjectPublicKeyInfo DER, as the platform's local signer."""
    from cryptography.hazmat.primitives import serialization

    der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return "local:" + hashlib.sha256(der).hexdigest()


def _envelope(payload_type: str, payload: dict[str, Any], signer: Any, kid: str) -> dict[str, Any]:
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    sig = signer(_pae(payload_type, payload_bytes))
    return {
        "payloadType": payload_type,
        "payload": base64.b64encode(payload_bytes).decode("ascii"),
        "signatures": [{"keyid": kid, "sig": base64.b64encode(sig).decode("ascii")}],
    }


def _jwk(public_key: Any, kid: str) -> dict[str, str]:
    nums = public_key.public_numbers()

    def b64(n: int) -> str:
        return base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()

    return {"kty": "EC", "crv": "P-256", "x": b64(nums.x), "y": b64(nums.y), "kid": kid}


def build() -> dict[str, bytes]:
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    signer = _local_ecdsa_signer(private_key)
    kid = _key_id(private_key.public_key())

    full = _org_chain()
    covered = [e for e in full if e["id"] <= ANCHORED_THROUGH]
    leaves = [e["entry_hash"] for e in covered]
    root = _merkle_root(leaves)
    checkpoint = _envelope(
        _CHECKPOINT_PAYLOAD_TYPE,
        {
            "schema_version": 1,
            "org_id": ORG_ID,
            "tree_size": len(leaves),
            "merkle_root": root,
            "first_audit_id": covered[0]["id"],
            "last_audit_id": covered[-1]["id"],
            "signed_at": CHECKPOINT_SIGNED_AT,
            "signer_key_id": kid,
        },
        signer,
        kid,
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
            "policy_version_id": RETENTION_POLICY_ID,
            "rule_id": RETENTION_RULE_ID,
            "reason": "retention_elapsed",
            "pruned_at": PRUNED_AT,
        }
        for e in full
        if e["id"] in PRUNED
    ]
    tombstone_doc = {
        "format": _TOMBSTONES_FORMAT,
        "org_id": ORG_ID,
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
                "mirror_commit": MIRROR_COMMIT,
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
        "scope": {"type": "org", "org_id": ORG_ID},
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
        "bundle_id": BUNDLE_ID,
        "generated_at": GENERATED_AT,
        "generator": "scripts/build_console_fixture.py",
        "signer_key_id": kid,
        "org_id": ORG_ID,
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
    files["manifest.json"] = json.dumps(_envelope(MANIFEST_TYPE, manifest, signer, kid)).encode()
    files["jwks.json"] = json.dumps({"keys": [_jwk(private_key.public_key(), kid)]}).encode()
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
