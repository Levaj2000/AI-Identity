import Link from "next/link";
import { Archive, Check, FolderOpen, GitCommitHorizontal, ListChecks, ShieldCheck } from "lucide-react";
import { cn } from "@/lib/cn";
import { manifest } from "@/lib/console/bundle";

/**
 * The console frame: skip link, top bar, rail, main, tab bar.
 *
 * The rail and the phone bar carry only the surfaces this build has. A rail item that leads
 * nowhere is a muted label, and the whole point of the console is that its labels are facts.
 */
const nav = [
  { label: "Case File", href: "/console", icon: FolderOpen },
  { label: "Chain", href: "/console/chain", icon: ListChecks },
  { label: "Checkpoints", href: "/console/checkpoints", icon: GitCommitHorizontal },
  { label: "Retention", href: "/console/retention", icon: Archive },
  { label: "Verification", href: "/console/verify", icon: ShieldCheck },
] as const;

export function ConsoleShell({
  current,
  children,
}: {
  current: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#console-main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:border focus:border-ink focus:bg-canvas focus:px-3 focus:py-2 focus:text-body-sm focus:font-medium"
      >
        Skip to content
      </a>

      <header className="flex h-16 shrink-0 items-center gap-3 border-b border-hairline px-4 lg:gap-4 lg:px-6">
        <Link href="/" className="flex items-center gap-2.5" aria-label="AI Identity — home">
          <span className="flex h-[22px] w-[22px] items-center justify-center rounded-control bg-ink text-canvas">
            <Check size={12} strokeWidth={3} aria-hidden />
          </span>
          <span className="hidden text-[15px] font-semibold tracking-[-0.01em] lg:inline">
            AI Identity
          </span>
        </Link>

        <span aria-hidden className="hidden h-5 w-px bg-hairline lg:block" />

        {/* At 390px the bundle id is the first thing to go: the page states it under the heading. */}
        <span className="min-w-0 truncate text-body-sm text-ink">Case File</span>
        <span className="hidden font-console-mono text-label text-ink-tertiary sm:inline">
          {manifest.bundle_id}
        </span>
        <span className="inline-flex h-[22px] shrink-0 items-center rounded-control border border-ghost-line px-2 text-label caps text-ink-secondary">
          Sample
        </span>

        <Link
          href="/docs"
          className="ml-auto shrink-0 text-label text-ink-secondary transition-colors hover:text-ink"
        >
          Documentation
        </Link>
      </header>

      <div className="flex flex-1">
        <aside className="hidden w-[232px] shrink-0 flex-col border-r border-hairline lg:flex">
          <nav aria-label="Console" className="px-2 py-3">
            <ul>
              {nav.map((item) => {
                const active = item.label === current;
                const Icon = item.icon;
                return (
                  <li key={item.label}>
                    <Link
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex h-10 items-center gap-2.5 rounded-control px-2.5 text-body-sm",
                        active
                          ? "border-l-2 border-l-ink bg-well"
                          : "text-ink-secondary transition-colors hover:bg-hairline-soft hover:text-ink",
                      )}
                    >
                      <Icon size={15} aria-hidden className={active ? "text-ink" : "text-steel"} />
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>

          <div className="mt-auto border-t border-hairline bg-well px-4 py-4">
            <p className="text-label caps text-ink-secondary">Format</p>
            <p className="mt-1 font-console-mono text-meta font-medium">{manifest.format}</p>
            <p className="mt-0.5 text-label text-ink-secondary">
              verifier {manifest.verifier_version}
            </p>
          </div>
        </aside>

        <main id="console-main" tabIndex={-1} className="min-w-0 flex-1 px-4 py-6 pb-24 md:px-9 md:py-7 lg:pb-7">
          {children}
        </main>
      </div>

      <nav
        aria-label="Console sections"
        className="fixed inset-x-4 bottom-5 z-30 grid h-16 grid-cols-5 rounded-sheet border border-steel bg-canvas lg:hidden"
      >
        {nav.map((item) => {
          const Icon = item.icon;
          const active = item.label === current;
          return (
            <Link
              key={item.label}
              href={item.href}
              aria-current={active ? "page" : undefined}
              className="flex flex-col items-center justify-center gap-1"
            >
              <Icon size={16} aria-hidden className={active ? "text-ink" : "text-steel"} />
              <span
                className={cn(
                  "text-[10.5px] leading-none",
                  active
                    ? "pb-0.5 font-semibold text-ink shadow-[inset_0_-2px_0_var(--color-ink)]"
                    : "text-ink-secondary",
                )}
              >
                {item.label}
              </span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
