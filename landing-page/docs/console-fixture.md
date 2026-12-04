# Console fixture provenance

`src/data/console-fixture/` is a **real Case File bundle**, not a mock:

- **Built with the CLI's own bundle factory** — `cli/test_bundle.py`'s `_parts()` / `_files()`,
  which build the per-organisation chain, an ECDSA P-256 signed Merkle checkpoint, RFC 6962
  inclusion proofs, a retention tombstone with its receipt, and a DSSE-signed manifest.
- **Parameters chosen to exercise every state the format can express**: 12 audit ids, one pruned
  row (id 5, bridged by a tombstone), two rows not yet anchored (ids 11–12, listed as `pending`).
- **Verified by `cli/ai_identity_verify.py bundle`** with the matching JWKS:

  ```
  result: verified
  P: VERIFIED      11 events, 9 anchored, 2 pending, 1 tombstoned
  K: VERIFIED      11 entries verified, 0 not covered
  W: UNAVAILABLE   not run: offline (pass --online to check)
  ```

  The JSON that produced those lines is committed as `verify-result.json`, and the console
  prints it rather than re-deriving anything.

## What is committed

| File | What it is |
| --- | --- |
| `manifest.json` | The DSSE envelope: `payloadType`, base64 JCS payload, one ECDSA P-256 signature |
| `case-file-f1e2d3c4-2026-09-29.json` | The forensic report: 11 rows, each on both the platform chain and the org chain |
| `evidence-anchor/checkpoints.json` | The signed Merkle checkpoint the anchored rows prove against |
| `evidence-anchor/inclusion-proofs.json` | A proof per anchored row, plus the pending ids |
| `retention/tombstones.json` | The tombstone for the pruned row, with its receipt and cited checkpoint |
| `jwks.json` | The public key that the fixture's test signer published (kid `local:test`) |
| `verify-result.json` | The verifier's JSON output for the bundle above |

The embedded verifier, `verify.command` and `README.md` are inventory entries in the manifest but
their bytes are not committed here — the console lists all seven members from the signed
inventory, so their digests appear on screen without the files being duplicated in `src/`.

## What this means for the console

Nothing in the console recomputes a hash. It reads `manifest.json` for the inventory and counts,
and it prints `verify-result.json` for the outcomes. Two implementations of the same digest would
be two answers to one question; the answer that counts is the verifier's.

## Regenerating

The fixture is tied to the CLI at the commit that introduced this directory. To rebuild it, run
that commit's `cli/test_bundle.py` factory with the same parameters (`count=12`, `prune=(5,)`,
`pending=(11, 12)`) and re-capture `--json bundle` output. It is committed rather than generated
at build time so the console has no Python dependency.
