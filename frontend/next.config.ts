import type { NextConfig } from "next";

// Recruiter sign-in goes through this site's own origin (/api/auth/* is proxied to the API), so the refresh-token
// cookie is first-party. Browsers that block third-party cookies (Safari, Firefox strict mode) keep the session.
// Everything else calls the API directly with a bearer token and never needs a cookie.
const API_ORIGIN = (process.env.API_PROXY_TARGET || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  async rewrites() {
    return [{ source: "/api/auth/:path*", destination: `${API_ORIGIN}/api/auth/:path*` }];
  },
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
