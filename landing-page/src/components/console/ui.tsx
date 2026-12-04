import { Check } from "lucide-react";
import { cn } from "@/lib/cn";

/**
 * The console's small vocabulary: a bordered chip for a state the record states in words, an
 * aqua chip only for a verification outcome, a document sheet for something being inspected,
 * and the checkpoint band that closes a register.
 */

export function OutlineChip({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-[22px] items-center rounded-control border border-ghost-line px-2 text-label whitespace-nowrap",
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Aqua means verified and nothing else. It is never used for a link, an icon or decoration. */
export function VerifiedChip({ label = "Verified" }: { label?: string }) {
  return (
    <span className="inline-flex h-[22px] items-center gap-1 rounded-control bg-aqua px-2 text-label font-medium caps text-aqua-ink">
      <Check size={11} strokeWidth={3} aria-hidden />
      {label}
    </span>
  );
}

const corners = [
  "absolute -top-px -left-px h-[11px] w-[11px] border-t-[1.5px] border-l-[1.5px] border-ink",
  "absolute -top-px -right-px h-[11px] w-[11px] border-t-[1.5px] border-r-[1.5px] border-ink",
  "absolute -bottom-px -left-px h-[11px] w-[11px] border-b-[1.5px] border-l-[1.5px] border-ink",
  "absolute -right-px -bottom-px h-[11px] w-[11px] border-r-[1.5px] border-b-[1.5px] border-ink",
];

/** A document artefact: steel border, four ink corner brackets. Only for something inspected. */
export function ArtifactSheet({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("relative border border-steel bg-canvas", className)}>
      {corners.map((corner) => (
        <span key={corner} aria-hidden className={corner} />
      ))}
      {children}
    </div>
  );
}

/**
 * The band that closes a register: the signed root the rows are proven against, and what the
 * verifier made of it. Aqua because it is a verification outcome, not because it is a header.
 */
export function CheckpointStrip({
  root,
  treeSize,
  outcome,
}: {
  root: string;
  treeSize: number;
  outcome: string;
}) {
  return (
    <div className="flex flex-col gap-1 bg-aqua px-4 py-2.5 text-aqua-ink sm:flex-row sm:items-center sm:gap-6">
      <span className="flex items-center gap-2 text-label font-medium caps">
        <Check size={13} strokeWidth={3} aria-hidden />
        Merkle checkpoint
      </span>
      {/* 64 hex characters do not fit a 390px phone: the root breaks rather than the page. */}
      <span className="min-w-0 font-console-mono text-meta [overflow-wrap:anywhere] break-all">{root}</span>
      <span className="font-console-mono text-meta tabular-nums sm:ml-auto sm:shrink-0">
        tree size {treeSize} · {outcome}
      </span>
    </div>
  );
}

/** A label-and-value list inside a sheet: the record's own fields, one per line. */
export function FieldList({
  rows,
}: {
  rows: Array<{ label: string; value: React.ReactNode; hint?: string }>;
}) {
  return (
    <dl>
      {rows.map((row) => (
        <div
          key={row.label}
          className="flex flex-col gap-0.5 border-b border-hairline-soft px-4 py-2.5 last:border-b-0 lg:min-h-10 lg:flex-row lg:items-baseline lg:gap-4 lg:py-2"
        >
          <dt className="text-label caps text-ink-tertiary lg:w-[164px] lg:shrink-0">{row.label}</dt>
          <dd className="min-w-0 font-console-mono text-meta [overflow-wrap:anywhere]">
            {row.value}
            {row.hint ? (
              <span className="mt-0.5 block font-console text-[12px] text-ink-tertiary">
                {row.hint}
              </span>
            ) : null}
          </dd>
        </div>
      ))}
    </dl>
  );
}
