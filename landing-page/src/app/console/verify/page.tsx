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

const TIERS: Array<{ id: Tier; what: string; needs: string }> = [
  {
    id: "P",
    what: "Manifest signature, the file inventory against it, and the chain's shape.",
    needs: "the bundle only",
  },
  {
    id: "K",
    what: "Every row's entry hash recomputed from its own preimage, then linked to the row before it.",
    needs: "the record only",
  },
  {
    id: "W",
    what: "The signed checkpoint compared with the copy published on the mirror.",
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

  return (
    <ConsoleShell current="Verification">
      <div className="flex flex-col gap-1 lg:flex-row lg:items-baseline lg:gap-3">
        <h1 className="font-display text-[30px] leading-none text-ink lg:text-heading">
          Verification
        </h1>
        <span className="flex items-center gap-2">
          {solved ? <VerifiedChip label={verification.result} /> : (
            <OutlineChip>{verification.result}</OutlineChip>
          )}
        </span>
      </div>

      <p className="mt-2 max-w-[620px] text-body-sm text-ink-secondary">
        Three tiers, each proven with less trust than the one before it. This screen shows the
        verifier&apos;s output for {manifest.bundle_id}, including the tier it could not run.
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
                <dd className="min-w-0 font-mono text-meta [overflow-wrap:anywhere]">{row.value}</dd>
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
                <span className="font-mono text-body-sm lg:w-[52px] lg:shrink-0">Tier {tier.id}</span>

                <span className="lg:w-[92px] lg:shrink-0">
                  {verified ? (
                    <VerifiedChip />
                  ) : (
                    <OutlineChip className="text-ink-secondary">{value.outcome}</OutlineChip>
                  )}
                </span>

                <span className="min-w-0 flex-1">
                  <span className="block text-body-sm">{tier.what}</span>
                  <span className="mt-0.5 block font-mono text-meta text-ink-secondary">
                    {detailFor(tier.id).join(" · ")}
                  </span>
                </span>

                <span
                  className={cn(
                    "shrink-0 text-label lg:w-[132px] lg:text-right",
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

      <p className="mt-6 max-w-[620px] text-label text-ink-secondary">
        {solved
          ? "Tiers P and K verified offline. Tier W is unavailable here because it compares the checkpoint with a published mirror, which needs the network — the one claim this bundle cannot make on its own."
          : "This bundle did not verify. The tier that rejected it names the reason; nothing on this screen is a summary of the others."}
      </p>
    </ConsoleShell>
  );
}
