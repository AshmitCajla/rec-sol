import Link from "next/link";

export default function Home() {
  return (
    <div className="flex flex-col min-h-screen">
      <nav className="border-b border-border/40 bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/60">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
              <span className="text-primary-foreground font-bold text-sm">R</span>
            </div>
            <span className="font-semibold text-lg">Rec-sol</span>
          </div>
          <div className="flex items-center gap-4">
            <Link
              href="/login"
              className="text-sm text-muted-foreground hover:text-foreground transition-colors"
            >
              Sign In
            </Link>
            <Link
              href="/register"
              className="inline-flex items-center justify-center rounded-md text-sm font-medium bg-primary text-primary-foreground hover:bg-primary/90 h-9 px-4 py-2 transition-colors"
            >
              Get Started
            </Link>
          </div>
        </div>
      </nav>

      <main className="flex-1">
        <section className="max-w-7xl mx-auto px-6 py-24 text-center">
          <div className="inline-flex items-center rounded-full border px-3 py-1 text-xs font-medium text-muted-foreground mb-6">
            AI-Powered Technical Screening
          </div>
          <h1 className="text-4xl sm:text-6xl font-bold tracking-tight mb-6 max-w-3xl mx-auto">
            Technical interviews that hiring managers{" "}
            <span className="text-primary">actually trust</span>
          </h1>
          <p className="text-lg text-muted-foreground max-w-2xl mx-auto mb-10">
            Conduct structured, adaptive voice interviews at scale. Every score backed by
            evidence from what the candidate actually said. No bias, no inconsistency,
            no scheduling headaches.
          </p>
          <div className="flex items-center justify-center gap-4">
            <Link
              href="/register"
              className="inline-flex items-center justify-center rounded-md text-sm font-medium bg-primary text-primary-foreground hover:bg-primary/90 h-11 px-8 transition-colors"
            >
              Start Screening
            </Link>
            <Link
              href="/architecture"
              className="inline-flex items-center justify-center rounded-md text-sm font-medium border border-input bg-background hover:bg-accent hover:text-accent-foreground h-11 px-8 transition-colors"
            >
              View Architecture
            </Link>
          </div>
        </section>

        <section className="max-w-7xl mx-auto px-6 py-16">
          <div className="grid md:grid-cols-3 gap-8">
            <div className="rounded-lg border bg-card p-6">
              <div className="h-10 w-10 rounded-md bg-primary/10 flex items-center justify-center mb-4">
                <svg className="h-5 w-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
                </svg>
              </div>
              <h3 className="font-semibold mb-2">Adaptive Voice Interviews</h3>
              <p className="text-sm text-muted-foreground">
                AI interviewer probes deeper on strong answers, clarifies weak ones, and manages
                time across competencies — just like a skilled human interviewer.
              </p>
            </div>
            <div className="rounded-lg border bg-card p-6">
              <div className="h-10 w-10 rounded-md bg-primary/10 flex items-center justify-center mb-4">
                <svg className="h-5 w-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
              </div>
              <h3 className="font-semibold mb-2">Evidence-Backed Evaluations</h3>
              <p className="text-sm text-muted-foreground">
                Every score is tied to specific quotes from the transcript. No black-box verdicts —
                recruiters see exactly what the candidate said and what was expected.
              </p>
            </div>
            <div className="rounded-lg border bg-card p-6">
              <div className="h-10 w-10 rounded-md bg-primary/10 flex items-center justify-center mb-4">
                <svg className="h-5 w-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
              </div>
              <h3 className="font-semibold mb-2">Scale Without Compromise</h3>
              <p className="text-sm text-muted-foreground">
                Screen hundreds of candidates with consistent quality. Every interview follows the
                same rubric, with state machine reliability and automatic recovery.
              </p>
            </div>
          </div>
        </section>

        <section className="max-w-7xl mx-auto px-6 py-16">
          <h2 className="text-2xl font-bold text-center mb-12">How It Works</h2>
          <div className="grid md:grid-cols-4 gap-6">
            {[
              { step: "1", title: "Set Up", desc: "Define the role, competencies, and question blueprint." },
              { step: "2", title: "Share Link", desc: "Send candidates a unique, expiring interview link." },
              { step: "3", title: "AI Interviews", desc: "Candidates have a natural voice conversation with the AI." },
              { step: "4", title: "Review", desc: "Get evidence-backed evaluations with confidence scores." },
            ].map((item) => (
              <div key={item.step} className="text-center">
                <div className="h-10 w-10 rounded-full bg-primary text-primary-foreground flex items-center justify-center mx-auto mb-3 font-bold">
                  {item.step}
                </div>
                <h3 className="font-semibold mb-1">{item.title}</h3>
                <p className="text-sm text-muted-foreground">{item.desc}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="border-t border-border/40 py-6">
        <div className="max-w-7xl mx-auto px-6 flex items-center justify-between text-sm text-muted-foreground">
          <span>Rec-sol - AI Technical Screening Platform</span>
          <Link href="/architecture" className="hover:text-foreground transition-colors">
            Architecture
          </Link>
        </div>
      </footer>
    </div>
  );
}
