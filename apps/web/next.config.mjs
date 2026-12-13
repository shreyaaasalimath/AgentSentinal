/** @type {import('next').NextConfig} */
const api = process.env.AS_API_INTERNAL_URL || "http://127.0.0.1:8000";
export default {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    // Same-origin proxy so the session cookie (HttpOnly, SameSite=Lax) and CSRF header work without CORS.
    return [{ source: "/api/:path*", destination: `${api}/api/:path*` }];
  },
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "X-Frame-Options", value: "DENY" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "Content-Security-Policy", value: "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'" },
      ],
    }];
  },
};
