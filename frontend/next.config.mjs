/** @type {import('next').NextConfig} */
const backendInternalUrl = process.env.BACKEND_INTERNAL_URL?.replace(/\/$/, "");

const nextConfig = {
  poweredByHeader: false,
  experimental: {
    optimizePackageImports: ["@astryxdesign/core"],
  },
  async headers() {
    return [
      {
        source: "/((?!_next/static|_next/image|icon\\.svg|favicon\\.ico).*)",
        headers: [
          {
            key: "Cache-Control",
            value: "no-store, max-age=0",
          },
        ],
      },
    ];
  },
  async rewrites() {
    if (!backendInternalUrl) return [];
    return [
      {
        source: "/api/:path*",
        destination: `${backendInternalUrl}/api/:path*`,
      },
      {
        source: "/health",
        destination: `${backendInternalUrl}/health`,
      },
      {
        source: "/ready",
        destination: `${backendInternalUrl}/ready`,
      },
      {
        source: "/health/ready",
        destination: `${backendInternalUrl}/health/ready`,
      },
    ];
  },
};

export default nextConfig;
