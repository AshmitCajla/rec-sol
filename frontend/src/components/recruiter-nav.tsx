"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { auth } from "@/lib/api";

const LINKS: Array<[string, string]> = [
  ["/dashboard", "Overview"], ["/dashboard/people", "Candidates"], ["/dashboard/candidates", "Manage by job"],
  ["/dashboard/templates", "Templates"], ["/dashboard/settings", "Settings"],
];

/** Top navigation for recruiter pages that do not have their own header. */
export function RecruiterNav() {
  const path = usePathname();
  const router = useRouter();
  return (
    <nav className="sticky top-0 z-20 border-b border-border/40 bg-background/80 backdrop-blur">
      <div className="max-w-7xl mx-auto px-6 h-14 flex items-center justify-between">
        <div className="flex items-center gap-8">
          <Link href="/dashboard" className="flex items-center gap-2.5">
            <div className="h-7 w-7 rounded-lg bg-primary flex items-center justify-center">
              <span className="text-primary-foreground font-bold text-xs">R</span>
            </div>
            <span className="font-semibold">Rec-sol</span>
          </Link>
          <div className="hidden md:flex items-center gap-1 text-sm">
            {LINKS.map(([href, label]) => (
              <Link key={href} href={href} aria-current={path === href ? "page" : undefined}
                className={`px-3 py-1.5 rounded-md ${path === href ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-muted/60"}`}>
                {label}
              </Link>
            ))}
          </div>
        </div>
        <button onClick={() => void auth.logout().finally(() => router.push("/login"))}
          className="text-sm text-muted-foreground hover:text-foreground">Sign out</button>
      </div>
      <div className="md:hidden flex gap-1 overflow-x-auto px-4 pb-2 text-sm">
        {LINKS.map(([href, label]) => (
          <Link key={href} href={href} aria-current={path === href ? "page" : undefined}
            className={`shrink-0 px-3 py-1.5 rounded-md ${path === href ? "bg-muted text-foreground" : "text-muted-foreground"}`}>
            {label}
          </Link>
        ))}
      </div>
    </nav>
  );
}
