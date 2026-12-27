import type { NextConfig } from "next";

const API_URL = process.env.API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // The Dockerfile asks for a build that runs without node_modules. "next start" can't use it.
  output: process.env.STANDALONE ? "standalone" : undefined,
  // The browser only talks to this server, which passes /api on to the Python API.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/:path*` }];
  },
  // A large search can take longer than the default 30 seconds.
  experimental: { proxyTimeout: 300_000 },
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
