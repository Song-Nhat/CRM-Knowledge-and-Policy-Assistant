/** @type {import('next').NextConfig} */
const backendInternalUrl = process.env.BACKEND_INTERNAL_URL?.replace(/\/$/, "");

const nextConfig = {
  poweredByHeader: false,
  experimental: {
    optimizePackageImports: ["@astryxdesign/core", "@astryxdesign/theme-neutral"],
  },
  async headers() {
    const noStoreHeaders = [
      {
        key: "Cache-Control",
        value: "no-store, max-age=0",
      },
    ];
    return [
      {
        source: "/((?!_next/static|_next/image|api(?:/|$)|.*\\.(?:svg|ico|png|webp|woff2)$).*)",
        headers: noStoreHeaders,
      },
      {
        source: "/api/:path*",
        headers: noStoreHeaders,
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
    ];
  },
};

export default nextConfig;
