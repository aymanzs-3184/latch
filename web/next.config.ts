import type { NextConfig } from "next";

// Same-origin API (docs/DECISIONS.md D9): the browser calls /api/v1/... on this origin and
// Next.js proxies to the API, so the case cookie is first-party (Safari blocks third-party).
const useMocks = process.env.NEXT_PUBLIC_API_MOCKS === '1';
// 127.0.0.1, not localhost: Node resolves localhost to ::1 first and uvicorn listens on IPv4 only.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";
// Optional standalone comparison service for development; other API routes keep their origin.
const COMPARISON_API_ORIGIN = process.env.COMPARISON_API_ORIGIN;
// Supply only the object-store origins used for direct uploads and redacted pages.
const objectOrigins = (process.env.OBJECT_STORE_ORIGINS ?? (useMocks ? '' : 'http://localhost:9000'))
  .split(',').filter(Boolean).map(value => new URL(value.trim()).origin).join(' ');

const nextConfig: NextConfig = {
  // Pin the workspace root to web/. A stray lockfile in a parent folder would otherwise be taken
  // as the root (Next.js warns "inferred your workspace root").
  outputFileTracingRoot: process.cwd(),
  // Hide the Next.js dev-tools badge in development.
  devIndicators: false,
  webpack(config, { isServer }) {
    // MSW forbids its browser entry in Node. All requests here run after hydration.
    if (isServer) config.resolve.alias['msw/browser'] = false;
    return config;
  },
  async rewrites() {
    // The hosted browser demo has no backend. Never proxy its requests to localhost.
    if (useMocks) return [];
    return [
      ...(COMPARISON_API_ORIGIN ? [{ source: '/api/v1/comparisons', destination: `${COMPARISON_API_ORIGIN}/v1/comparisons` }] : []),
      { source: "/api/:path*", destination: `${API_ORIGIN}/:path*` },
    ];
  },
  async headers() {
    return [
      { source: '/:path*', headers: [
        { key: 'Referrer-Policy', value: 'no-referrer' },
        { key: 'X-Content-Type-Options', value: 'nosniff' },
        { key: 'Permissions-Policy', value: 'camera=(self)' },
        { key: 'Content-Security-Policy', value: `default-src 'self'; script-src 'self' 'unsafe-inline' ${process.env.NODE_ENV === 'development' ? "'unsafe-eval'" : ''}; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data: ${objectOrigins}; connect-src 'self' ${process.env.NODE_ENV === 'development' ? 'ws: wss:' : ''} ${objectOrigins}; worker-src 'self' blob:; frame-src 'none'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` },
      ] },
      { source: '/report/:path*', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
      { source: '/compare', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
      { source: '/api/:path*', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
    ];
  },
};

export default nextConfig;
