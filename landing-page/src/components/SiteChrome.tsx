"use client";

import { usePathname } from "next/navigation";
import Nav from "./Nav";
import Footer from "./Footer";

/**
 * The site's chrome — skip link, nav, main, footer — for every marketing route.
 *
 * The console is an application inside the site, not a page of it: it paints its own paper,
 * carries its own top bar and rail, and supplies its own `main` landmark. Rendering the
 * marketing nav and footer around it would put two navigations on one screen and two `main`
 * elements in one document.
 *
 * Route groups would express this too, but they would mean moving twenty-nine route
 * directories and re-reviewing a diff where nothing changed but the folder names. One
 * conditional at the chrome boundary is the smaller, reversible change.
 */
export default function SiteChrome({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "";
  const isConsole = pathname === "/console" || pathname.startsWith("/console/");

  if (isConsole) {
    return <div className="console-surface min-h-screen">{children}</div>;
  }

  return (
    <>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-[100] focus:px-4 focus:py-2 focus:bg-[rgb(166,218,255)] focus:text-[rgb(4,7,13)] focus:rounded-lg focus:font-medium focus:text-sm"
      >
        Skip to main content
      </a>
      <Nav />
      <main id="main-content">{children}</main>
      <Footer />
    </>
  );
}
