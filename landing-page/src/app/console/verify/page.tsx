import type { Metadata } from "next";
import { ConsoleShell } from "@/components/console/chrome";
import { ArtifactSheet, OutlineChip, VerifiedChip } from "@/components/console/ui";
import { cn } from "@/lib/cn";
import { manifest, verification } from "@/lib/console/bundle";
import { instant, num } from "@/lib/console/format";

export const metadata: Metadata = {
  title: "Verification",
};

type Tier = "P" | "K" | "W";

/*
 * What each tier checks and what it needs, in the words of
 * docs/forensics/export-bundle-format.md (section 2, "Three tiers", and section 7).
 */
const TIERS: Array<{ id: Tier; name: string; what: string; needs: string }> = [
  {
    id: "P",
    name: "Public",
    what: "Manifest signature and inventory, checkpoint signatures, inclusion proofs bound to the exported rows, org-chain structure as issued, and tombstone accounting for every gap.",
    needs: "the bundle and the JWKS",
  },
  {
    id: "K",
    name: "Key-holder",
    what: "Every row's org-chain HMAC recomputed under the org verify key, and the report signature checked. The verify key can also forge, so this tier is for the key holder, not the public.",
    needs: "the org verify key",
  },
  {
    id: "W",
    name: "Witness",
    what: "Every checkpoint the bundle relies on is found, byte-identical, in the public feed, or in the mirror when the feed cannot answer.",
    needs: "the network",
  },
];

const detailFor = (tier: Tier) => {
  if (tier === "P") {
    const value = verification.tiers.P;
    return [
      `${num(value.events)} events`,
      `${num(value.anchored)} anchored`,
      `${num(value.pending)} pending`,
      `${num(value.tombstoned)} tombstoned`,
      value.completeness_claimed ? "completeness claimed" : "no completeness claim",
    ];
  }
  if (tier === "K") {
    const value = verification.tiers.K;
    return [
      `${num(value.entries_verified)} entries verified`,
      `${num(value.entries_not_covered)} not covered`,
    ];
  }
  return [verification.tiers.W.reason ?? "not run"];
};

/**
 * What the bundled verifier made of this Case File.
 *
 * The results are the CLI's own output, captured when the bundle was verified — not a
 * restatement of the bundle's claims. A tier the verifier could not run is reported as
 * unavailable with its reason, because a green page that quietly drops a tier is the failure
 * mode this product exists to prevent.
 */
export default function VerificationPage() {
  const solved = verification.result === "verified";
  const ids: Tier[] = ["P", "K", "W"];
  const passed = ids.filter((id) => verification.tiers[id].outcome === "VERIFIED");
  const notRun = ids.filter((id) => verification.tiers[id].outcome === "UNAVAILABLE");
  const rejected = ids.filter((id) => verification.tiers[id].outcome === "REJECTED");
  const tierList = (list: Tier[]) => list.map((id) => `Tier ${id}`).join(" and ");
  const summary = [
    passed.length ? `${tierList(passed)} verified.` : null,
    notRun.length
      ? `${tierList(notRun)} unavailable: an input the tier needs was not supplied, which is not a failure and is never shown as verified.`
      : null,
    rejected.length
      ? `${tierList(rejected)} rejected. The tier names the check that failed.`
      : null,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <ConsoleShell current="Verification">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-console-display text-[30px] leading-none text-ink lg:text-heading">
          Verification
        </h1>
        <span className="flex items-center gap-2">
          {solved ? <VerifiedChip label={verification.result} /> : (
            <OutlineChip>{verification.result}</OutlineChip>
          )}
        </span>
      </div>

      <p className="mt-2 max-w-[620px] text-body-sm text-ink-secondary">
        Three tiers with different trust inputs, reported separately and never blended into one
        &quot;valid&quot;. This screen shows the verifier&apos;s output for {manifest.bundle_id}, including
        any tier it could not run.
      </p>

      <section aria-label="Verifier run" className="mt-6 max-w-[880px]">
        <ArtifactSheet>
          <dl>
            {[
              { label: "Tool", value: `${verification.tool} ${verification.version}` },
              { label: "Command", value: verification.command },
              { label: "Format", value: verification.format },
              { label: "Scope", value: `${verification.scope.type} · ${verification.scope.org_id}` },
              { label: "Run at", value: instant(verification.timestamp) },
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
        </ArtifactSheet>
      </section>

      <section aria-label="Tiers" className="mt-10">
        <h2 className="text-[11px] caps text-ink-tertiary">Tiers</h2>
        <ul className="mt-2 max-w-[1000px] border-t border-ink">
          {TIERS.map((tier) => {
            const value = verification.tiers[tier.id];
            const verified = value.outcome === "VERIFIED";
            return (
              <li
                key={tier.id}
                className="flex flex-col gap-2 border-b border-hairline-soft py-3.5 lg:flex-row lg:items-baseline lg:gap-5"
              >
                <span className="lg:w-[92px] lg:shrink-0">
                  <span className="block font-console-mono text-body-sm">Tier {tier.id}</span>
                  <span className="block text-label text-ink-tertiary">{tier.name}</span>
                </span>

                <span className="lg:w-[92px] lg:shrink-0">
                  {verified ? (
                    <VerifiedChip />
                  ) : (
                    <OutlineChip className="text-ink-secondary">{value.outcome}</OutlineChip>
                  )}
                </span>

                <span className="min-w-0 flex-1">
                  <span className="block text-body-sm">{tier.what}</span>
                  <span className="mt-0.5 block font-console-mono text-meta text-ink-secondary">
                    {detailFor(tier.id).join(" · ")}
                  </span>
                </span>

                <span
                  className={cn(
                    "shrink-0 text-label lg:w-[164px] lg:text-right",
                    verified ? "text-ink-secondary" : "text-ink-tertiary",
                  )}
                >
                  needs {tier.needs}
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      <p className="mt-6 max-w-[620px] text-label text-ink-secondary">{summary}</p>
    </ConsoleShell>
  );
}
