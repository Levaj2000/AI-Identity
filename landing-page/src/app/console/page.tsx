import type { Metadata } from "next";
import { ConsoleShell } from "@/components/console/chrome";
import { ArtifactSheet, CheckpointStrip } from "@/components/console/ui";
import { checkpoint, envelope, manifest, proofs, verification } from "@/lib/console/bundle";
import { instant, num, shortDigest } from "@/lib/console/format";

/** The one signature in the manifest, shortened to what identifies it. */
const signature = envelope.signatures[0];
const signatureLabel = `${signature.keyid} · ${
  Buffer.from(signature.sig, "base64").length
} byte DER ECDSA P-256`;

/** Which tiers the verifier passed, in its own words; never a fixed string. */
const verifiedTiers = (["P", "K", "W"] as const).filter(
  (tier) => verification.tiers[tier].outcome === "VERIFIED",
);
const stripOutcome =
  verifiedTiers.length === 0
    ? `result: ${verification.result}`
    : `verified at ${verifiedTiers.length === 1 ? "tier" : "tiers"} ${verifiedTiers.join(" and ")}`;

export const metadata: Metadata = {
  title: "Case File",
};

/** Roles the manifest states, in the format's own words. */
const ROLE_LABEL: Record<string, string> = {
  report: "the record",
  verifier: "the verifier that checks this bundle",
  runner: "the shell runner",
  readme: "the human guide",
  checkpoints: "signed Merkle checkpoints",
  proofs: "inclusion proofs",
  tombstones: "tombstones for pruned rows",
};

const counts = [
  { label: "Events", value: manifest.counts.events },
  { label: "Anchored", value: manifest.counts.anchored },
  { label: "Pending", value: manifest.counts.pending },
  { label: "Tombstoned", value: manifest.counts.tombstoned },
];

/**
 * A Case File as the bundle states it.
 *
 * Every figure is read from `manifest.json` — the signed inventory — so the screen cannot claim
 * a file, a count or a range the bundle does not carry. Nothing is recomputed here: the digests
 * are the ones the manifest signs, and the one verification result on the page is the verifier's.
 */
export default function CaseFilePage() {
  const files = [...manifest.files].sort((a, b) => a.role.localeCompare(b.role));

  return (
    <ConsoleShell current="Case File">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-console-display text-[30px] leading-none text-ink lg:text-heading">Case File</h1>
        <span className="font-console-mono text-label text-ink-secondary">{manifest.bundle_id}</span>
        <span className="text-label text-ink-secondary">
          <span className="tabular-nums">{num(manifest.counts.events)}</span> events
        </span>
      </div>

      <p className="mt-2 max-w-[620px] text-body-sm text-ink-secondary">
        One signed bundle: a forensic record, the files that travel with it, and the signed
        checkpoint its rows are anchored to. The inventory below is the manifest&apos;s own list —
        every file in the archive appears once, and a file that is not on it is a rejection.
      </p>

      {/* Four figures, in the record's own arithmetic. */}
      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-4 border-t border-ink pt-3 sm:grid-cols-4">
        {counts.map((count) => (
          <div key={count.label}>
            <dt className="text-[11px] caps text-ink-tertiary">{count.label}</dt>
            <dd className="mt-1 font-console-mono text-subfigure tabular-nums leading-none">
              {num(count.value)}
            </dd>
          </div>
        ))}
      </dl>

      <p className="mt-3 max-w-[620px] text-label text-ink-secondary">
        {manifest.range
          ? `Audit ids ${num(manifest.range.first_audit_id)} to ${num(manifest.range.last_audit_id)}. `
          : null}
        {manifest.counts.tombstoned > 0
          ? `${num(manifest.counts.tombstoned)} of those ${
              manifest.counts.tombstoned === 1 ? "ids was" : "ids were"
            } pruned by retention and ${
              manifest.counts.tombstoned === 1 ? "is" : "are"
            } bridged by a tombstone, so the record holds ${num(manifest.counts.events)} events and no gap is silent.`
          : `Nothing in that range was pruned: the record holds all ${num(manifest.counts.events)} events.`}
      </p>

      <section aria-label="Manifest" className="mt-8 max-w-[880px]">
        <h2 className="text-[11px] caps text-ink-tertiary">Signed manifest</h2>
        <ArtifactSheet className="mt-2">
          <dl>
            {[
              { label: "Format", value: manifest.format, mono: true },
              { label: "Schema version", value: String(manifest.schema_version), mono: true },
              { label: "Generated", value: instant(manifest.generated_at), mono: true },
              { label: "Generator", value: manifest.generator, mono: true },
              { label: "Scope", value: `${manifest.scope.type} · ${manifest.scope.org_id}`, mono: true },
              { label: "Signer key", value: manifest.signer_key_id, mono: true },
              { label: "Payload type", value: envelope.payloadType, mono: true },
              { label: "Verifier", value: manifest.verifier_version, mono: true },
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
            <span className="text-label text-ink-secondary">
              Exactly one signature, over the payload type above
            </span>
            <span className="ml-auto font-console-mono text-label text-ink-tertiary">{signatureLabel}</span>
          </div>
        </ArtifactSheet>
      </section>

      <section aria-label="File inventory" className="mt-10">
        <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
          <h2 className="text-[11px] caps text-ink-tertiary">Signed inventory</h2>
          <span className="text-label text-ink-secondary">
            <span className="tabular-nums">{manifest.files.length}</span> files
          </span>
        </div>

        <div className="mt-2 overflow-x-auto">
          <table className="w-full max-w-[1000px] border-t border-ink">
            <caption className="sr-only">
              Every file in the Case File bundle, its role and the SHA-256 the manifest signs
            </caption>
            <thead>
              <tr className="h-9 border-b border-hairline text-[11px] tracking-[0.035em] caps text-ink-tertiary">
                <th scope="col" className="w-[128px] px-2 font-normal lg:px-3.5">
                  Role
                </th>
                <th scope="col" className="px-2 font-normal lg:px-3.5">
                  Path
                </th>
                <th scope="col" className="w-[140px] px-2 font-normal lg:px-3.5">
                  SHA-256
                </th>
              </tr>
            </thead>
            <tbody>
              {files.map((file) => (
                <tr key={file.path} className="h-12 border-b border-hairline-soft">
                  <td className="px-2 lg:px-3.5">
                    <span className="font-console-mono text-meta">{file.role}</span>
                    <span className="mt-0.5 block text-[12px] text-ink-tertiary">
                      {ROLE_LABEL[file.role] ?? "—"}
                    </span>
                  </td>
                  <td className="px-2 font-console-mono text-meta lg:px-3.5">{file.path}</td>
                  <td className="px-2 font-console-mono text-meta tabular-nums text-ink-secondary lg:px-3.5">
                    {shortDigest(file.sha256)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="mt-6">
        <CheckpointStrip
          root={checkpoint.merkle_root}
          treeSize={proofs.proofs[0]?.tree_size ?? 0}
          outcome={stripOutcome}
        />
      </div>

      <p className="mt-3 max-w-[620px] text-label text-ink-secondary">
        The root above is the signed Merkle root every anchored row proves against.{" "}
        {verification.tiers.W.outcome === "VERIFIED"
          ? "Tier W found it, byte-identical, in the public record."
          : `Tier W, which looks for it in the public feed or mirror, is ${verification.tiers.W.outcome.toLowerCase()}${
              verification.tiers.W.reason ? `: ${verification.tiers.W.reason}` : ""
            }. This screen makes no claim that the checkpoint was public.`}
      </p>
    </ConsoleShell>
  );
}
