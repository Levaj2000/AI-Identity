# Console fixture provenance

`src/data/console-fixture/` is a **real Case File bundle**, not a mock.

- **Built by `scripts/build_console_fixture.py`**, which uses the helpers of the verifier's own
  test suite (`cli/test_verify.py`): the per-organisation chain, an ECDSA P-256 signed Merkle
  checkpoint, RFC 6962 inclusion proofs, a retention tombstone with its receipt, and a
  DSSE-signed manifest.
- **A timeline that is internally consistent**, with every state the format can express:
  - audit ids 1 to 12 on one org chain
  - one signed checkpoint over ids 1 to 10 (`tree_size` 10)
  - id 5 pruned by retention after that checkpoint, bridged by a tombstone that cites it
  - ids 11 and 12 written after the checkpoint was signed, so no checkpoint covers them:
    they are `pending` in the sense `docs/forensics/export-bundle-format.md` gives the word
- **Verified by `cli/ai_identity_verify.py bundle`** with the matching JWKS and the test
  suite's public HMAC key:

  ```
  result: verified
  P: VERIFIED      11 events, 9 anchored, 2 pending, 1 tombstoned
  K: VERIFIED      11 entries verified, 0 not covered
  W: UNAVAILABLE   not run: offline (pass --online to check)
  ```

  The JSON that produced those lines is committed as `verify-result.json`, and the console
  prints it and does not re-derive anything.

## What is committed

| File | What it is |
| --- | --- |
| `manifest.json` | The DSSE envelope: `payloadType`, base64 payload, one ECDSA P-256 signature |
| `case-file-7bf6316f-2026-12-04.json` | The forensic report: 11 rows, each on both the platform chain and the org chain |
| `evidence-anchor/checkpoints.json` | The signed Merkle checkpoint the anchored rows prove against |
| `evidence-anchor/inclusion-proofs.json` | A proof per anchored row, plus the pending ids |
| `retention/tombstones.json` | The tombstone for the pruned row, with its receipt and cited checkpoint |
| `jwks.json` | The public key of the builder's throwaway signer (kid `local:` plus the SHA-256 of its public key, the form the platform's local signer uses) |
| `verify-result.json` | The verifier's JSON output for the bundle above |

The embedded verifier, `verify.command` and `README.md` are inventory entries in the manifest.
Their bytes are fixed placeholders defined in the builder, not committed here: the console lists
all seven members from the signed inventory, so their digests appear on screen without the files
being duplicated in `src/`.

## What this means for the console

Nothing in the console recomputes a hash. It reads `manifest.json` for the inventory and counts,
and it prints `verify-result.json` for the outcomes. Two implementations of the same digest would
be two answers to one question; the answer that counts is the verifier's.

Sentences on screen that state a count, a range or a tier outcome are built from those two
files as well, so regenerating the fixture cannot leave the prose behind.

## Regenerating

From the repository root:

```
python scripts/build_console_fixture.py
```

The script signs with a fresh in-memory key on every run, so every signature and `jwks.json`
change together; the chain hashes, the Merkle root and the placeholder digests do not. It refuses
to write anything unless the verifier returns `result: verified`.

`cli/test_console_fixture.py` runs in the normal `pytest` suite. It rebuilds the archive from
the committed members, re-verifies it with the current verifier, compares the tiers with
`verify-result.json`, and checks two things the verifier does not: that no pending id falls
inside a signed checkpoint's range, and that the checkpoint's `tree_size` equals the anchored
rows plus the pruned ones. The fixture is committed, not generated at build time, so the console
has no Python dependency.
