import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // The floating "N" dev badge sits on top of the sidebar's bottom-left corner; errors still show in the overlay.
  devIndicators: false,
};

export default nextConfig;
