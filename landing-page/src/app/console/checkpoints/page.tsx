import type { Metadata } from "next";
import { ConsoleShell } from "@/components/console/chrome";
import { ArtifactSheet, CheckpointStrip, FieldList } from "@/components/console/ui";
import {
  type CheckpointPayload,
  checkpoints,
  decodePayload,
  manifest,
  proofs,
  report,
  retention,
  signatureBytes,
  verification,
} from "@/lib/console/bundle";
import { instant, num, shortDigest } from "@/lib/console/format";

export const metadata: Metadata = {
  title: "Checkpoints",
};

interface Leaf {
  index: number;
  auditId: number;
  entryHash: string;
  state: "anchored" | "pruned";
  path: string[] | null;
}

/**
 * The leaves of one signed tree that this bundle can account for.
 *
 * An anchored row brings its own inclusion proof, which names its leaf index. A pruned row has
 * no proof, because it is no longer exported, but its tombstone cites a checkpoint whose frozen
 * leaf list still holds it. Both are lookups by the ids the bundle states, never a recomputation.
 */
const leavesOf = (root: string): Leaf[] => {
  const anchored: Leaf[] = proofs.proofs
    .filter((proof) => proof.merkle_root === root)
    .map((proof) => ({
      index: proof.index,
      auditId: proof.audit_id,
      entryHash: proof.entry_hash,
      state: "anchored",
      path: proof.proof,
    }));
  const frozen = retention.checkpoints.find((entry) => entry.merkle_root === root);
  const pruned: Leaf[] = retention.tombstones
    .filter((tombstone) => tombstone.merkle_root === root)
    .map((tombstone) => ({
      index: frozen ? frozen.audit_log_ids.indexOf(tombstone.audit_id) : -1,
      auditId: tombstone.audit_id,
      entryHash: tombstone.entry_hash,
      state: "pruned",
      path: null,
    }));
  return [...anchored, ...pruned].sort((a, b) => a.index - b.index);
};

/**
 * The signed Merkle checkpoints, the rows proven against them, and the rows not yet covered.
 *
 * Tier P verifies each checkpoint signature against the JWKS and replays every audit path. This
 * screen lists what the bundle carries for those checks and reports the verifier's outcome; it
 * replays nothing itself.
 */
export default function CheckpointsPage() {
  const tierP = verification.tiers.P;
  const pendingRows = proofs.pending.map((id) => ({
    id,
    row: report.events.find((event) => event.id === id) ?? null,
  }));

  return (
    <ConsoleShell current="Checkpoints">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-console-display text-[30px] leading-none text-ink lg:text-heading">
          Checkpoints
        </h1>
        <span className="font-console-mono text-label text-ink-secondary">{manifest.bundle_id}</span>
        <span className="text-label text-ink-secondary">
          <span className="tabular-nums">{num(checkpoints.length)}</span> signed{" "}
          {checkpoints.length === 1 ? "root" : "roots"}
        </span>
      </div>

      <p className="mt-2 max-w-[640px] text-body-sm text-ink-secondary">
        A checkpoint is a signed Merkle root over a run of this organisation&apos;s audit rows. A
        row is anchored when the bundle carries an RFC 6962 audit path from its entry hash to one
        of these roots. Tier P verifies each signature against the JWKS and replays every path;
        this screen lists what the bundle carries for those checks.
      </p>

      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-4 border-t border-ink pt-3 sm:grid-cols-4">
        {[
          { label: "Checkpoints", value: checkpoints.length },
          { label: "Proofs", value: proofs.proofs.length },
          { label: "Pending", value: proofs.pending.length },
          { label: "Tombstoned", value: retention.tombstones.length },
        ].map((count) => (
          <div key={count.label}>
            <dt className="text-[11px] caps text-ink-tertiary">{count.label}</dt>
            <dd className="mt-1 font-console-mono text-subfigure tabular-nums leading-none">
              {num(count.value)}
            </dd>
          </div>
        ))}
      </dl>

      {checkpoints.map((entry) => {
        const payload = decodePayload<CheckpointPayload>(entry.envelope);
        const signature = entry.envelope.signatures[0];
        const leaves = leavesOf(entry.merkle_root);
        const anchored = leaves.filter((leaf) => leaf.state === "anchored").length;
        const pruned = leaves.length - anchored;
        const unlisted = payload.tree_size - leaves.length;

        return (
          <section key={entry.merkle_root} aria-label="Checkpoint" className="mt-8">
            <h2 className="text-[11px] caps text-ink-tertiary">Signed checkpoint</h2>
            <ArtifactSheet className="mt-2 max-w-[880px]">
              <FieldList
                rows={[
                  { label: "Merkle root", value: payload.merkle_root },
                  { label: "Tree size", value: `${num(payload.tree_size)} leaves` },
                  {
                    label: "Audit ids",
                    value: `${num(payload.first_audit_id)} to ${num(payload.last_audit_id)}`,
                  },
                  { label: "Signed at", value: instant(payload.signed_at) },
                  { label: "Signer key", value: payload.signer_key_id },
                  { label: "Organisation", value: payload.org_id },
                  { label: "Schema version", value: String(payload.schema_version) },
                  { label: "Payload type", value: entry.envelope.payloadType },
                ]}
              />
              <div className="flex flex-wrap items-center gap-3 border-t border-hairline px-4 py-2.5">
                <span className="text-label text-ink-secondary">
                  {entry.envelope.signatures.length === 1
                    ? "Exactly one signature, over the payload type above"
                    : `${entry.envelope.signatures.length} signatures`}
                </span>
                <span className="ml-auto font-console-mono text-label text-ink-tertiary">
                  {signature.keyid} · {signatureBytes(signature)} byte DER ECDSA P-256
                </span>
              </div>
            </ArtifactSheet>

            <div className="mt-6 flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
              <h3 className="text-[11px] caps text-ink-tertiary">Leaves this bundle accounts for</h3>
              <span className="text-label text-ink-secondary">
                {num(anchored)} anchored, {num(pruned)} pruned
                {unlisted > 0 ? `, ${num(unlisted)} not in this export` : ""}
              </span>
            </div>

            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[720px] max-w-[1000px] border-t border-ink">
                <caption className="sr-only">
                  Each leaf of the signed tree that an exported row or a tombstone accounts for
                </caption>
                <thead>
                  <tr className="h-9 border-b border-hairline text-left text-[11px] tracking-[0.035em] caps text-ink-tertiary">
                    <th scope="col" className="w-[64px] px-2 font-normal lg:px-3.5">
                      Leaf
                    </th>
                    <th scope="col" className="w-[84px] px-2 font-normal lg:px-3.5">
                      Audit id
                    </th>
                    <th scope="col" className="w-[140px] px-2 font-normal lg:px-3.5">
                      Entry hash
                    </th>
                    <th scope="col" className="w-[110px] px-2 font-normal lg:px-3.5">
                      State
                    </th>
                    <th scope="col" className="px-2 font-normal lg:px-3.5">
                      Audit path
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {leaves.map((leaf) => (
                    <tr
                      key={leaf.auditId}
                      className={
                        leaf.state === "pruned"
                          ? "border-b border-hairline-soft bg-well"
                          : "border-b border-hairline-soft"
                      }
                    >
                      <td className="px-2 py-3 font-console-mono text-meta tabular-nums lg:px-3.5">
                        {leaf.index < 0 ? "unknown" : leaf.index}
                      </td>
                      <td className="px-2 py-3 font-console-mono text-meta tabular-nums lg:px-3.5">
                        {leaf.auditId}
                      </td>
                      <td className="px-2 py-3 font-console-mono text-meta lg:px-3.5">
                        {shortDigest(leaf.entryHash)}
                      </td>
                      <td className="px-2 py-3 text-body-sm lg:px-3.5">{leaf.state}</td>
                      <td className="px-2 py-3 lg:px-3.5">
                        {leaf.path ? (
                          <span className="font-console-mono text-meta text-ink-secondary [overflow-wrap:anywhere]">
                            {leaf.path.length === 0
                              ? "single leaf, empty path"
                              : leaf.path.map((hash) => shortDigest(hash, 4, 4)).join("  ")}
                          </span>
                        ) : (
                          <span className="text-label text-ink-secondary">
                            No proof: the row is no longer exported. Its tombstone cites this
                            root, and the frozen leaf list holds it at this index.
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="mt-6">
              <CheckpointStrip
                root={entry.merkle_root}
                treeSize={payload.tree_size}
                outcome={`Tier P ${tierP.outcome.toLowerCase()}`}
              />
            </div>
          </section>
        );
      })}

      <section aria-label="Pending rows" className="mt-10 max-w-[880px]">
        <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
          <h2 className="text-[11px] caps text-ink-tertiary">Not yet anchored</h2>
          <span className="text-label text-ink-secondary">
            <span className="tabular-nums">{num(pendingRows.length)}</span>{" "}
            {pendingRows.length === 1 ? "row" : "rows"}
          </span>
        </div>
        {pendingRows.length === 0 ? (
          <p className="mt-2 border-t border-ink pt-3 text-body-sm text-ink-secondary">
            Every exported row has an inclusion proof.
          </p>
        ) : (
          <ul className="mt-2 border-t border-ink">
            {pendingRows.map(({ id, row }) => (
              <li
                key={id}
                className="flex flex-col gap-1 border-b border-hairline-soft py-3 lg:flex-row lg:items-baseline lg:gap-5"
              >
                <span className="font-console-mono text-meta tabular-nums lg:w-[64px] lg:shrink-0">
                  {id}
                </span>
                <span className="font-console-mono text-meta lg:w-[140px] lg:shrink-0">
                  {row ? shortDigest(row.entry_hash) : "not in the record"}
                </span>
                <span className="text-label text-ink-secondary">
                  {row ? `written ${instant(row.created_at)}` : null}
                </span>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-3 max-w-[640px] text-label text-ink-secondary">
          A pending row is on the chain but no signed checkpoint covers it yet. The verifier
          reports it as unanchored, not as a failure: the chain still links it, and a later
          checkpoint will anchor it.
        </p>
      </section>

      <p className="mt-6 max-w-[640px] text-label text-ink-secondary">
        Tier P: {tierP.outcome}, with {num(tierP.anchored)} anchored, {num(tierP.pending)} pending
        and {num(tierP.tombstoned)} tombstoned. Whether a checkpoint was also public is Tier W,
        which is {verification.tiers.W.outcome.toLowerCase()} for this bundle.
      </p>
    </ConsoleShell>
  );
}
