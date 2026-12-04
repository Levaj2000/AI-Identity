import manifestEnvelope from "@/data/console-fixture/manifest.json";
import reportDocument from "@/data/console-fixture/case-file-f1e2d3c4-2026-09-29.json";
import checkpointDocument from "@/data/console-fixture/evidence-anchor/checkpoints.json";
import proofDocument from "@/data/console-fixture/evidence-anchor/inclusion-proofs.json";
import tombstoneDocument from "@/data/console-fixture/retention/tombstones.json";
import verifyDocument from "@/data/console-fixture/verify-result.json";
import jwksDocument from "@/data/console-fixture/jwks.json";

/**
 * The Case File bundle the console reads.
 *
 * Every shape here is the one `docs/forensics/export-bundle-format.md` specifies and the one
 * `cli/ai_identity_verify.py` accepts — this is not a model of the format, it is the format.
 * The fixture beside it was built with the CLI's own bundle factory and verified by the CLI
 * (`result: verified`, tiers P and K VERIFIED, W UNAVAILABLE offline); see
 * `docs/console-fixture.md` for provenance.
 *
 * Nothing is computed here. The console reads what the bundle says and does not re-hash it:
 * two implementations of a hash is two answers to one question, and the answer that matters is
 * the verifier's.
 */

export interface DsseSignature {
  keyid: string;
  sig: string;
}

export interface DsseEnvelope {
  payloadType: string;
  /** base64(JCS-canonical payload) */
  payload: string;
  signatures: DsseSignature[];
}

export interface ManifestFile {
  path: string;
  sha256: string;
  role: string;
}

export interface ManifestPayload {
  schema_version: number;
  format: string;
  bundle_id: string;
  generated_at: string;
  generator: string;
  signer_key_id: string;
  org_id: string;
  scope: { type: string; org_id: string };
  range: { first_audit_id: number; last_audit_id: number } | null;
  counts: { events: number; anchored: number; pending: number; tombstoned: number };
  verifier_version: string;
  files: ManifestFile[];
}

/** One row of the forensic report: an audit entry on both chains. */
export interface ChainRow {
  id: number;
  agent_id: string;
  endpoint: string;
  method: string;
  decision: string;
  cost_estimate_usd: number | null;
  latency_ms: number | null;
  request_metadata: { status_code?: number; model?: string } | null;
  created_at: string;
  /** Platform-wide chain. */
  prev_hash: string;
  entry_hash: string;
  /** Per-organisation chain, the completeness proof. */
  prev_hash_org: string;
  entry_hash_org: string;
  org_chain_seq: number;
}

export interface ReportDocument {
  report_id: string;
  generated_at: string;
  events: ChainRow[];
  chain_verification: unknown;
  report_signature: unknown;
  scope: { type: string; org_id: string };
}

export interface InclusionProof {
  audit_id: number;
  entry_hash: string;
  index: number;
  tree_size: number;
  merkle_root: string;
  proof: string[];
}

/**
 * `evidence-anchor/checkpoints.json` is a top-level array of signed roots — not an object with
 * a `checkpoints` key. The verifier reads it positionally, so the console does too.
 */
export type CheckpointDocument = Array<{ merkle_root: string; envelope: DsseEnvelope }>;

export interface Tombstone {
  audit_id: number;
  org_chain_seq: number;
  entry_hash: string;
  entry_hash_org: string;
  checkpoint_id: string;
  merkle_root: string;
  event_id: string;
  policy_version_id: string;
  rule_id: string;
  reason: string;
  pruned_at: string;
}

/** The signed statement inside a checkpoint's DSSE envelope. */
export interface CheckpointPayload {
  schema_version: number;
  org_id: string;
  tree_size: number;
  merkle_root: string;
  first_audit_id: number;
  last_audit_id: number;
  signed_at: string;
  signer_key_id: string;
}

/** The audit-chain row a reaper run wrote when it pruned; it anchors the tombstones. */
export interface TombstoneReceipt {
  id: string;
  event_type: string;
  payload: { count: number; merkle_root: string };
  created_by: string;
  created_at: string;
  audit_log_id: number | null;
}

/**
 * A checkpoint a tombstone cites, with the tree frozen at prune time. `leaves` and
 * `audit_log_ids` are unsigned; the verifier binds them to the signed root and tree size.
 */
export interface CitedCheckpoint {
  merkle_root: string;
  envelope: DsseEnvelope;
  audit_log_ids: number[];
  leaves: string[];
  mirror_commit: string | null;
}

export interface RetentionDocument {
  format: string;
  org_id: string;
  range: { first_audit_id: number; last_audit_id: number };
  tombstones: Tombstone[];
  receipts: TombstoneReceipt[];
  checkpoints: CitedCheckpoint[];
}

/** Section 7 of the bundle format. `PRE-V1` is Tier P only: a bundle with no manifest. */
export type TierOutcome = "VERIFIED" | "UNAVAILABLE" | "REJECTED" | "PRE-V1";

export interface VerifyTierP {
  outcome: TierOutcome;
  events: number;
  anchored: number;
  pending: number;
  tombstoned: number;
  structure_checked: boolean;
  completeness_claimed: boolean;
}

export interface VerifyTierK {
  outcome: TierOutcome;
  entries_verified: number;
  entries_not_covered: number;
}

export interface VerifyTierW {
  outcome: TierOutcome;
  reason?: string;
}

export interface VerifyResult {
  tool: string;
  version: string;
  command: string;
  timestamp: string;
  result: string;
  format: string;
  scope: { type: string; org_id: string };
  tiers: { P: VerifyTierP; K: VerifyTierK; W: VerifyTierW };
}

/**
 * Unwrap a JSON import.
 *
 * A bundler may hand a JSON module to an ES import as the object itself or as a namespace with
 * a `default`; both are correct depending on the interop settings, and picking one silently
 * breaks at build time rather than at type-check time.
 */
const json = <T,>(module: unknown): T =>
  ((module as { default?: unknown }).default ?? module) as T;

export const decodePayload = <T,>(envelope: DsseEnvelope): T =>
  JSON.parse(Buffer.from(envelope.payload, "base64").toString("utf8")) as T;

export const envelope = json<DsseEnvelope>(manifestEnvelope);
export const manifest: ManifestPayload = decodePayload<ManifestPayload>(envelope);
export const report = json<ReportDocument>(reportDocument);
export const checkpoints = json<CheckpointDocument>(checkpointDocument);
export const proofs = json<{ proofs: InclusionProof[]; pending: number[] }>(proofDocument);
export const retention = json<RetentionDocument>(tombstoneDocument);
export const verification = json<{ result: VerifyResult }>(verifyDocument).result;
export const jwks = json<{
  keys: Array<{ kty: string; crv: string; kid: string; x: string; y: string }>;
}>(jwksDocument);

/** The checkpoint the proofs cite — the first (and in this bundle only) signed root. */
export const checkpoint = checkpoints[0];

/**
 * Ids the manifest's range claims but the record no longer holds.
 *
 * A gap is not an absence: each missing id must be bridged by a tombstone, or the verifier
 * reports an unaccounted deletion. Computing it from the range and the rows is what lets the
 * Chain screen show the hole instead of quietly listing eleven of twelve.
 */
export const missingIds: number[] =
  manifest.range === null
    ? []
    : Array.from(
        { length: manifest.range.last_audit_id - manifest.range.first_audit_id + 1 },
        (_, offset) => manifest.range!.first_audit_id + offset,
      ).filter((id) => !report.events.some((row) => row.id === id));

/** The tombstone that bridges a gap, if the bundle carries one. */
export const tombstoneFor = (id: number) =>
  retention.tombstones.find((tombstone) => tombstone.audit_id === id) ?? null;

/** How many rows the verifier could not anchor, so the screen can say it plainly. */
export const pendingIds = proofs.pending;

/** Decoded bytes of a base64 signature, for stating its size. No verification happens here. */
export const signatureBytes = (signature: DsseSignature) =>
  Buffer.from(signature.sig, "base64").length;

/** The inclusion proof the bundle carries for an exported row, if it is anchored. */
export const proofFor = (id: number) =>
  proofs.proofs.find((proof) => proof.audit_id === id) ?? null;

/** The receipt a tombstone names, looked up by id as the verifier does. */
export const receiptFor = (tombstone: Tombstone) =>
  retention.receipts.find((receipt) => receipt.id === tombstone.event_id) ?? null;

/** The frozen checkpoint a tombstone cites, looked up by root as the verifier does. */
export const citedCheckpointFor = (tombstone: Tombstone) =>
  retention.checkpoints.find((entry) => entry.merkle_root === tombstone.merkle_root) ?? null;

/** Tiers the verifier passed, for sentences that must not outlive the result they state. */
export const verifiedTiers = (["P", "K", "W"] as const).filter(
  (tier) => verification.tiers[tier].outcome === "VERIFIED",
);
