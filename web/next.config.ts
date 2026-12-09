import type { NextConfig } from "next";

// The FastAPI backend. The browser only ever talks to this Next.js app; requests to /api are
// passed through to FastAPI, so the session cookie stays on one site (SameSite=Strict) and
// no cross-site permissions (CORS) are ever needed.
const API_URL = process.env.API_URL ?? "http://127.0.0.1:8000";

const isDev = process.env.NODE_ENV !== "production";

// Content Security Policy: the browser may load scripts, styles and data only from this
// site. Development needs 'unsafe-eval' and a websocket for live reloading.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  `connect-src 'self'${isDev ? " ws:" : ""}`,
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // Next.js would write its own AGENTS.md into web/; the project's single rule file is the
  // AGENTS.md at the repository root.
  agentRules: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
