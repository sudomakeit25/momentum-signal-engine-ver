"use client";

/** The last resort: shown when the frame around every page (sidebar, ticker
 *  bar, providers) throws, which the page-level error.tsx cannot catch. It
 *  replaces the root layout, so it brings its own <html> and <body> and uses
 *  no app styles or providers (one of them may be what failed). */
export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ background: "#09090b", color: "#e4e4e7", fontFamily: "system-ui, sans-serif" }}>
        <div role="alert" style={{ maxWidth: 420, margin: "96px auto", padding: 24, textAlign: "center" }}>
          <h2 style={{ fontSize: 16, fontWeight: 600 }}>The app could not be shown</h2>
          <p style={{ marginTop: 8, fontSize: 14, color: "#a1a1aa" }}>
            Something failed while drawing it. Reloading usually fixes it.
          </p>
          <button
            onClick={reset}
            style={{ marginTop: 16, padding: "6px 12px", fontSize: 14, borderRadius: 6, border: "1px solid #3f3f46", background: "#18181b", color: "#e4e4e7", cursor: "pointer" }}
          >
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
