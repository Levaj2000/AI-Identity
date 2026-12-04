import type { Metadata } from "next";
import { ConsoleShell } from "@/components/console/chrome";
import { ArtifactSheet, FieldList } from "@/components/console/ui";
import {
  type CheckpointPayload,
  citedCheckpointFor,
  decodePayload,
  manifest,
  receiptFor,
  report,
  retention,
  verification,
} from "@/lib/console/bundle";
import { instant, num, shortDigest } from "@/lib/console/format";

export const metadata: Metadata = {
  title: "Retention",
};

/** The first surviving row after a pruned sequence: the row whose link the tombstone must bridge. */
const successorOf = (orgChainSeq: number) =>
  [...report.events]
    .sort((a, b) => a.org_chain_seq - b.org_chain_seq)
    .find((row) => row.org_chain_seq > orgChainSeq) ?? null;

/** Stored values set side by side. Equality of two strings, never a recomputed hash. */
const same = (left: string | null | undefined, right: string | null | undefined) =>
  left != null && right != null && left === right ? "same value" : "differs";

/**
 * What retention removed from this record, and the receipts that account for it.
 *
 * A pruned row leaves a tombstone: its place on the org chain, its hashes, the policy rule
 * that pruned it, and the checkpoint that had already anchored it. Tier P runs the tombstone
 * accounting; this screen lays out the stored values that accounting reads.
 */
export default function RetentionPage() {
  const tierP = verification.tiers.P;

  return (
    <ConsoleShell current="Retention">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-console-display text-[30px] leading-none text-ink lg:text-heading">
          Retention
        </h1>
        <span className="font-console-mono text-label text-ink-secondary">{manifest.bundle_id}</span>
        <span className="text-label text-ink-secondary">
          <span className="tabular-nums">{num(retention.tombstones.length)}</span>{" "}
          {retention.tombstones.length === 1 ? "tombstone" : "tombstones"}
        </span>
      </div>

      <p className="mt-2 max-w-[640px] text-body-sm text-ink-secondary">
        When retention prunes a row, the row&apos;s content goes and a tombstone stays: its
        sequence on the org chain, its hashes, the rule that pruned it, and the signed checkpoint
        that had already anchored it. That is what lets a verifier tell a pruned row from a
        deleted one. A gap with no tombstone is an unaccounted deletion, and a rejection.
      </p>

      <section aria-label="Tombstone document" className="mt-6 max-w-[880px]">
        <h2 className="text-[11px] caps text-ink-tertiary">retention/tombstones.json</h2>
        <ArtifactSheet className="mt-2">
          <FieldList
            rows={[
              { label: "Format", value: retention.format },
              { label: "Organisation", value: retention.org_id },
              {
                label: "Range",
                value: `audit ids ${num(retention.range.first_audit_id)} to ${num(
                  retention.range.last_audit_id,
                )}`,
              },
              { label: "Tombstones", value: num(retention.tombstones.length) },
              { label: "Receipts", value: num(retention.receipts.length) },
              { label: "Cited checkpoints", value: num(retention.checkpoints.length) },
            ]}
          />
        </ArtifactSheet>
      </section>

      {retention.tombstones.length === 0 ? (
        <p className="mt-8 max-w-[640px] border-t border-ink pt-3 text-body-sm text-ink-secondary">
          Nothing in this record&apos;s range was pruned.
        </p>
      ) : null}

      {retention.tombstones.map((tombstone) => {
        const receipt = receiptFor(tombstone);
        const cited = citedCheckpointFor(tombstone);
        const signed = cited ? decodePayload<CheckpointPayload>(cited.envelope) : null;
        const leafIndex = cited ? cited.audit_log_ids.indexOf(tombstone.audit_id) : -1;
        const leaf = cited && leafIndex >= 0 ? cited.leaves[leafIndex] : null;
        const successor = successorOf(tombstone.org_chain_seq);

        return (
          <section
            key={tombstone.audit_id}
            aria-label={`Tombstone for audit id ${tombstone.audit_id}`}
            className="mt-10 max-w-[880px]"
          >
            <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
              <h2 className="text-[11px] caps text-ink-tertiary">Tombstone</h2>
              <span className="font-console-mono text-label text-ink-secondary">
                audit id {tombstone.audit_id} · org sequence {tombstone.org_chain_seq}
              </span>
            </div>

            <ArtifactSheet className="mt-2">
              <FieldList
                rows={[
                  { label: "Reason", value: tombstone.reason },
                  { label: "Rule", value: tombstone.rule_id },
                  { label: "Policy version", value: tombstone.policy_version_id },
                  { label: "Pruned at", value: instant(tombstone.pruned_at) },
                  { label: "Entry hash (org)", value: tombstone.entry_hash_org },
                  { label: "Entry hash (platform)", value: tombstone.entry_hash },
                  { label: "Receipt", value: tombstone.event_id },
                  { label: "Checkpoint id", value: tombstone.checkpoint_id },
                  { label: "Merkle root", value: tombstone.merkle_root },
                ]}
              />
            </ArtifactSheet>

            <h3 className="mt-6 text-[11px] caps text-ink-tertiary">
              What the accounting reads
            </h3>
            <ul className="mt-2 border-t border-ink">
              <li className="border-b border-hairline-soft py-3">
                <p className="text-body-sm font-medium">The row existed under a signed root</p>
                {cited && signed ? (
                  <p className="mt-1 text-label text-ink-secondary">
                    The cited checkpoint was signed {instant(signed.signed_at)} over{" "}
                    {num(signed.tree_size)} leaves, audit ids {num(signed.first_audit_id)} to{" "}
                    {num(signed.last_audit_id)}. Its frozen leaf list holds{" "}
                    {num(cited.leaves.length)} leaves.{" "}
                    {leaf ? (
                      <>
                        Leaf {leafIndex} is{" "}
                        <span className="font-console-mono">{shortDigest(leaf)}</span>; the
                        tombstone&apos;s entry hash is{" "}
                        <span className="font-console-mono">
                          {shortDigest(tombstone.entry_hash)}
                        </span>
                        : {same(leaf, tombstone.entry_hash)}.
                      </>
                    ) : (
                      "This audit id is not in its frozen leaf list."
                    )}
                  </p>
                ) : (
                  <p className="mt-1 text-label text-ink-secondary">
                    The bundle carries no checkpoint with this tombstone&apos;s root.
                  </p>
                )}
              </li>

              <li className="border-b border-hairline-soft py-3">
                <p className="text-body-sm font-medium">The tombstone bridges the chain</p>
                {successor ? (
                  <p className="mt-1 text-label text-ink-secondary">
                    The next surviving row is audit id {successor.id}, org sequence{" "}
                    {successor.org_chain_seq}. Its stored previous hash is{" "}
                    <span className="font-console-mono">
                      {shortDigest(successor.prev_hash_org)}
                    </span>
                    ; the tombstone&apos;s org entry hash is{" "}
                    <span className="font-console-mono">
                      {shortDigest(tombstone.entry_hash_org)}
                    </span>
                    : {same(successor.prev_hash_org, tombstone.entry_hash_org)}.
                  </p>
                ) : (
                  <p className="mt-1 text-label text-ink-secondary">
                    No surviving row follows this sequence in the export.
                  </p>
                )}
              </li>

              <li className="border-b border-hairline-soft py-3">
                <p className="text-body-sm font-medium">A receipt records the prune</p>
                {receipt ? (
                  <p className="mt-1 text-label text-ink-secondary">
                    Receipt <span className="font-console-mono">{receipt.id}</span>, event type{" "}
                    <span className="font-console-mono">{receipt.event_type}</span>, written by{" "}
                    <span className="font-console-mono">{receipt.created_by}</span> at{" "}
                    {instant(receipt.created_at)} for {num(receipt.payload.count)}{" "}
                    {receipt.payload.count === 1 ? "row" : "rows"}.{" "}
                    {receipt.audit_log_id === null
                      ? "It names no audit row."
                      : receipt.audit_log_id > manifest.range!.last_audit_id
                        ? `It is itself audit row ${receipt.audit_log_id}, which falls after this export's range: the offline check confirms the receipt is present, not that its row is on the chain.`
                        : `It is itself audit row ${receipt.audit_log_id}.`}
                  </p>
                ) : (
                  <p className="mt-1 text-label text-ink-secondary">
                    The bundle carries no receipt with this id.
                  </p>
                )}
              </li>

              {cited ? (
                <li className="border-b border-hairline-soft py-3">
                  <p className="text-body-sm font-medium">Mirror commit</p>
                  <p className="mt-1 text-label text-ink-secondary">
                    {cited.mirror_commit ? (
                      <>
                        Recorded as{" "}
                        <span className="font-console-mono [overflow-wrap:anywhere]">
                          {cited.mirror_commit}
                        </span>
                        .{" "}
                      </>
                    ) : (
                      "None recorded. "
                    )}
                    Informational offline: only Tier W can check it, and Tier W is{" "}
                    {verification.tiers.W.outcome.toLowerCase()} for this bundle.
                  </p>
                </li>
              ) : null}
            </ul>
          </section>
        );
      })}

      <p className="mt-6 max-w-[640px] text-label text-ink-secondary">
        Tier P: {tierP.outcome}, {num(tierP.tombstoned)} tombstoned. Tier P verifies the cited
        checkpoint&apos;s signature, recomputes the root over the frozen leaves, and walks the
        org chain across each gap. The comparisons above are the stored values it reads, shown
        for inspection; the outcome is the verifier&apos;s.
      </p>
    </ConsoleShell>
  );
}
