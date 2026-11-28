import type { NextConfig } from "next";

const fastApiUrl = process.env.FASTAPI_URL?.replace(/\/+$/, "");

const nextConfig: NextConfig = {
  async rewrites() {
    if (!fastApiUrl) {
      return [];
    }

    return [
      {
        source: "/api/:path*",
        destination: `${fastApiUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
