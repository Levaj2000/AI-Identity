import type { Metadata } from "next";
import { Big_Shoulders, Barlow, Source_Code_Pro } from "next/font/google";

/**
 * The console's typography, scoped to this segment.
 *
 * The three families are declared here rather than in the root layout so the marketing pages —
 * which set Inter — do not download them. The variables land on this wrapper, which also sets
 * `font-console`, so the CSS variable and the element that reads it are the same element.
 */
const display = Big_Shoulders({
  variable: "--font-big-shoulders",
  subsets: ["latin"],
  display: "swap",
});

const sans = Barlow({
  variable: "--font-barlow",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  display: "swap",
});

const mono = Source_Code_Pro({
  variable: "--font-source-code",
  subsets: ["latin"],
  weight: ["400", "500"],
  display: "swap",
});

export const metadata: Metadata = {
  title: {
    default: "Case File console",
    template: "%s · Case File console",
  },
  description:
    "A Case File bundle: its signed manifest, its file inventory, the audit chain, the Merkle checkpoint it is anchored to, and what the bundled verifier makes of it.",
  robots: { index: false, follow: false },
};

export default function ConsoleLayout({ children }: { children: React.ReactNode }) {
  return (
    <div
      className={`${display.variable} ${sans.variable} ${mono.variable} min-h-screen font-console text-body antialiased`}
    >
      {children}
    </div>
  );
}
