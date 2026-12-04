import type { Metadata } from "next";
import { Inter } from "next/font/google";
import { Analytics } from "@vercel/analytics/next";
import { SpeedInsights } from "@vercel/speed-insights/next";
import SiteChrome from "@/components/SiteChrome";
import "@/framer/styles.css";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-inter",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://www.ai-identity.co"),
  title: {
    default: "AI Identity — Identity Infrastructure for AI Agents",
    template: "%s | AI Identity",
  },
  description:
    "Per-agent API keys, scoped permissions, and tamper-evident audit trails for autonomous AI agents. Deploy in 15 minutes.",
  verification: {
    google: "ff7e4cc223c9fc7c",
  },
  robots: { index: true, follow: true },
  openGraph: {
    siteName: "AI Identity",
    type: "website",
    images: [{ url: "/images/og-image.png", width: 1200, height: 630 }],
  },
  twitter: {
    card: "summary_large_image",
    site: "@AiIdentity",
    creator: "@AiIdentity",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={inter.variable}>
      <body className="min-h-screen bg-[rgb(4,7,13)] text-[rgb(213,219,230)]">
        {/* Chrome (skip link, nav, main, footer) for the site; the console paints its own. */}
        <SiteChrome>{children}</SiteChrome>
        <Analytics />
        <SpeedInsights />
      </body>
    </html>
  );
}
