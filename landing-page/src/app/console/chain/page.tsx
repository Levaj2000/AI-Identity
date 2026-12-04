import type { Metadata } from "next";
import { ConsoleShell } from "@/components/console/chrome";
import { ArtifactSheet, CheckpointStrip } from "@/components/console/ui";
import {
  checkpoint,
  missingIds,
  proofs,
  report,
  tombstoneFor,
} from "@/lib/console/bundle";
import { instant, money, num, shortDigest, shortUuid } from "@/lib/console/format";

export const metadata: Metadata = {
  title: "Chain",
};

/**
 * The forensic record, row by row, on both of its chains.
 *
 * Every audit row joins two chains: the platform chain shared by all tenants, and the
 * per-organisation chain whose sequence proves this org's record is complete. The org sequence
 * is the one the verifier walks at Tier K, so the register prints it — and prints the pruned row
 * as a hole with its tombstone, because a gap the reader cannot see is the failure mode this
 * product exists to prevent.
 */
export default function ChainPage() {
  const rows = report.events;
  const hashesCoincide = rows.every((row) => row.entry_hash === row.entry_hash_org);
  const treeSize = proofs.proofs[0]?.tree_size ?? 0;
  const present = `${num(rows.length)} ${rows.length === 1 ? "row" : "rows"} present`;
  const verification = report.chain_verification as {
    valid: boolean;
    chain_valid: boolean;
    total_entries: number;
    entries_verified: number;
    message: string;
  };

  return (
    <ConsoleShell current="Chain">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-console-display text-[30px] leading-none text-ink lg:text-heading">Chain</h1>
        <span className="font-console-mono text-label text-ink-secondary">{report.report_id}</span>
        <span className="text-label text-ink-secondary">
          <span className="tabular-nums">{num(rows.length)}</span> entries
        </span>
      </div>

      <p className="mt-2 max-w-[640px] text-body-sm text-ink-secondary">
        Each row is on two chains: the <strong className="font-medium text-ink">org chain</strong>,
        whose contiguous sequence is this organisation&apos;s completeness claim, and the{" "}
        <strong className="font-medium text-ink">platform chain</strong>, shared by every tenant.
        Tier P checks the org chain&apos;s stored links and sequence without any secret. Tier K
        recomputes each org-chain hash under the org verify key. The platform chain is not
        recomputed by any tier: only the platform holds its key.
        {hashesCoincide
          ? " In this sample both columns match, because the fixture builder writes both chains from one preimage. Production chains are keyed independently."
          : null}
      </p>

      <section aria-label="Report" className="mt-6 max-w-[880px]">
        <ArtifactSheet>
          <dl>
            {[
              { label: "Report", value: report.report_id, mono: true },
              { label: "Generated", value: instant(report.generated_at), mono: true },
              {
                label: "Entries",
                value: `${num(verification.total_entries)} exported, ${num(
                  verification.entries_verified,
                )} verified by the platform`,
                mono: true,
              },
              { label: "Report signature", value: shortDigest(report.report_signature as string, 8, 6), mono: true },
            ].map((row) => (
              <div
                key={row.label}
                className="flex flex-col gap-0.5 border-b border-hairline-soft px-4 py-2.5 last:border-b-0 lg:min-h-10 lg:flex-row lg:items-center lg:gap-4 lg:py-2"
              >
                <dt className="text-label caps text-ink-tertiary lg:w-[164px] lg:shrink-0">
                  {row.label}
                </dt>
                <dd className="min-w-0 font-console-mono text-meta [overflow-wrap:anywhere]">{row.value}</dd>
              </div>
            ))}
          </dl>
          <div className="flex flex-wrap items-center gap-3 border-t border-hairline px-4 py-2.5">
            {/* No aqua chip here: the checkpoint band at the foot is this screen's one aqua
                moment, and the report's own message says the same thing in words. */}
            <span className="text-label text-ink-secondary">{verification.message}</span>
            <span className="ml-auto font-console-mono text-label text-ink-tertiary">
              {verification.entries_verified} / {verification.total_entries} verified
            </span>
          </div>
        </ArtifactSheet>
      </section>

      {/* Phone: id, endpoint, decision and the org hash — never nine squeezed columns. */}
      <ul className="mt-8 border-t border-ink lg:hidden">
        {rows.map((row) => (
          <li key={row.id} className="border-b border-hairline-soft py-3">
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-console-mono text-label tabular-nums text-ink-secondary">
                {row.id}
              </span>
              <span className="font-console-mono text-meta">{row.endpoint}</span>
            </div>
            <div className="mt-1 flex items-baseline justify-between gap-3">
              <span className="text-label">{row.decision}</span>
              <span className="font-console-mono text-meta tabular-nums text-ink-secondary">
                {row.cost_estimate_usd === null ? "—" : money(row.cost_estimate_usd)}
              </span>
            </div>
            <p className="mt-1 font-console-mono text-[12px] [overflow-wrap:anywhere] break-all text-ink-tertiary">
              {shortDigest(row.entry_hash_org)}
            </p>
          </li>
        ))}
        {missingIds.map((id) => {
          const tombstone = tombstoneFor(id);
          return (
            <li key={`gap-${id}`} className="border-b border-hairline-soft bg-well py-3">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-console-mono text-label tabular-nums text-ink-secondary">{id}</span>
                <span className="text-label">pruned</span>
              </div>
              <p className="mt-1 text-[12px] text-ink-secondary">
                {tombstone
                  ? `${tombstone.reason} · ${tombstone.rule_id} · ${instant(tombstone.pruned_at)}`
                  : "no tombstone in this bundle"}
              </p>
            </li>
          );
        })}
      </ul>

      <div className="mt-8 hidden overflow-x-auto lg:block">
        <table className="w-full min-w-[1040px] border-t border-ink">
          <caption className="sr-only">
            Every row in the forensic record, with its org-chain sequence and both entry hashes
          </caption>
          <thead>
            <tr className="h-9 border-b border-hairline text-[11px] tracking-[0.035em] caps text-ink-tertiary">
              <th scope="col" className="w-[52px] px-2 font-normal lg:px-3.5">
                Id
              </th>
              <th scope="col" className="w-[136px] px-2 font-normal lg:px-3.5">
                Agent
              </th>
              <th scope="col" className="px-2 font-normal lg:px-3.5">
                Endpoint
              </th>
              <th scope="col" className="w-[84px] px-2 font-normal lg:px-3.5">
                Decision
              </th>
              <th scope="col" className="w-[86px] px-2 font-normal lg:px-3.5">
                Cost
              </th>
              <th scope="col" className="w-[80px] px-2 font-normal lg:px-3.5">
                Latency
              </th>
              <th scope="col" className="w-[158px] px-2 font-normal lg:px-3.5">
                Recorded
              </th>
              <th scope="col" className="w-[124px] px-2 font-normal lg:px-3.5">
                Entry (org)
              </th>
              <th scope="col" className="w-[124px] px-2 font-normal lg:px-3.5">
                Entry (platform)
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className="h-12 border-b border-hairline-soft">
                <td className="px-2 font-console-mono text-meta tabular-nums lg:px-3.5">{row.id}</td>
                <td className="px-2 font-console-mono text-meta text-ink-secondary lg:px-3.5">
                  {shortUuid(row.agent_id)}
                </td>
                <td className="px-2 lg:px-3.5">
                  <span className="block font-console-mono text-meta">{row.endpoint}</span>
                  <span className="mt-0.5 block text-[12px] text-ink-tertiary">
                    {row.method}
                    {row.request_metadata?.status_code
                      ? ` · ${row.request_metadata.status_code}`
                      : ""}
                  </span>
                </td>
                <td className="px-2 text-body-sm lg:px-3.5">{row.decision}</td>
                <td className="px-2 font-console-mono text-meta tabular-nums lg:px-3.5">
                  {row.cost_estimate_usd === null ? "—" : money(row.cost_estimate_usd)}
                </td>
                <td className="px-2 font-console-mono text-meta tabular-nums text-ink-secondary lg:px-3.5">
                  {row.latency_ms === null ? "—" : `${row.latency_ms} ms`}
                </td>
                <td className="px-2 font-console-mono text-meta tabular-nums text-ink-secondary lg:px-3.5">
                  {instant(row.created_at).replace(" UTC", "")}
                </td>
                <td className="px-2 font-console-mono text-meta tabular-nums lg:px-3.5">
                  {shortDigest(row.entry_hash_org)}
                </td>
                <td className="px-2 font-console-mono text-meta tabular-nums text-ink-secondary lg:px-3.5">
                  {shortDigest(row.entry_hash)}
                </td>
              </tr>
            ))}

            {/* The gap is a row: the record says a row was pruned, and the bundle carries the
                tombstone that bridges it, so the checkpoint's root still covers this id. */}
            {missingIds.map((id) => {
              const tombstone = tombstoneFor(id);
              return (
                <tr key={`gap-${id}`} className="border-b border-hairline-soft bg-well">
                  <td className="px-2 font-console-mono text-meta tabular-nums lg:px-3.5">{id}</td>
                  <td colSpan={8} className="px-2 py-2 lg:px-3.5">
                    <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                      <span className="text-body-sm font-medium">Pruned, not missing</span>
                      {tombstone ? (
                        <>
                          <span className="text-label text-ink-secondary">
                            {tombstone.reason} · rule {tombstone.rule_id} ·{" "}
                            {instant(tombstone.pruned_at)}
                          </span>
                          <span className="font-console-mono text-meta text-ink-secondary">
                            entry {shortDigest(tombstone.entry_hash_org)}
                          </span>
                          <span className="text-[12px] text-ink-tertiary">
                            the checkpoint&apos;s leaves still include this row
                          </span>
                        </>
                      ) : (
                        <span className="text-label text-ink-secondary">
                          No tombstone in this bundle — the verifier reports this as an
                          unaccounted deletion.
                        </span>
                      )}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="mt-6">
        <CheckpointStrip
          root={checkpoint.merkle_root}
          treeSize={treeSize}
          outcome={`covers ${num(proofs.proofs.length)} anchored and ${num(missingIds.length)} pruned`}
        />
      </div>

      <p className="mt-3 max-w-[640px] text-label text-ink-secondary">
        {present}, {num(missingIds.length)} pruned, {num(proofs.pending.length)} not yet anchored
        {proofs.pending.length ? ` (ids ${proofs.pending.join(", ")}, written after this checkpoint was signed)` : ""}.
        A pruned row is accounted for by its tombstone, which cites a checkpoint whose leaves
        still include it. Whether each check passed is on the Verification screen.
      </p>
    </ConsoleShell>
  );
}
