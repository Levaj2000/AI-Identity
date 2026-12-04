#!/usr/bin/env python3
"""The bundle the /console pages render must still verify, and must be honest.

landing-page/src/data/console-fixture/ is built by scripts/build_console_fixture.py.
These tests rebuild the archive from the committed members, run the current
verifier over it, and check the invariants the verifier does not enforce on its
own but the console states on screen.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))

from test_verify import TEST_HMAC_KEY, _have_cryptography, _run_cmd

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "landing-page" / "src" / "data" / "console-fixture"

# Inventoried members the console does not import; bytes match the builder's.
PLACEHOLDERS = {
    "ai_identity_verify.py": b"# embedded verifier\n",
    "verify.command": b"#!/bin/sh\n",
    "README.md": b"# Case File\n",
}
MEMBERS = (
    "manifest.json",
    "case-file-f1e2d3c4-2026-09-29.json",
    "evidence-anchor/checkpoints.json",
    "evidence-anchor/inclusion-proofs.json",
    "retention/tombstones.json",
)


def _load(name: str) -> Any:
    return json.loads((FIXTURE / name).read_text(encoding="utf-8"))


def _decode(envelope: dict[str, Any]) -> dict[str, Any]:
    return json.loads(base64.b64decode(envelope["payload"]))


@unittest.skipUnless(_have_cryptography(), "cryptography package not installed")
class TestConsoleFixture(unittest.TestCase):
    def test_committed_bundle_verifies_as_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "bundle.zip")
            with zipfile.ZipFile(archive, "w") as zf:
                for name in MEMBERS:
                    zf.writestr(name, (FIXTURE / name).read_bytes())
                for name, data in PLACEHOLDERS.items():
                    zf.writestr(name, data)
            code, out, err = _run_cmd(
                ["--json", "bundle", archive, "--jwks", str(FIXTURE / "jwks.json")],
                env_key=TEST_HMAC_KEY,
            )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        recorded = _load("verify-result.json")["result"]
        self.assertEqual(result["result"], recorded["result"])
        self.assertEqual(result["tiers"], recorded["tiers"])

    def test_pending_ids_lie_outside_every_signed_checkpoint(self):
        # The spec defines pending as "not yet covered by any checkpoint". The
        # verifier only checks the proofs it is given, so this is enforced here.
        proofs = _load("evidence-anchor/inclusion-proofs.json")
        ranges = [_decode(c["envelope"]) for c in _load("evidence-anchor/checkpoints.json")]
        for audit_id in proofs["pending"]:
            for cp in ranges:
                self.assertFalse(
                    cp["first_audit_id"] <= audit_id <= cp["last_audit_id"],
                    f"pending id {audit_id} is inside checkpoint {cp['merkle_root']}",
                )

    def test_checkpoint_leaves_are_the_anchored_rows_plus_the_pruned_ones(self):
        # The Chain screen says the tree covers N anchored rows and M pruned rows.
        proofs = _load("evidence-anchor/inclusion-proofs.json")
        tombstones = _load("retention/tombstones.json")["tombstones"]
        (checkpoint,) = [_decode(c["envelope"]) for c in _load("evidence-anchor/checkpoints.json")]
        self.assertEqual(checkpoint["tree_size"], len(proofs["proofs"]) + len(tombstones))


if __name__ == "__main__":
    unittest.main()
