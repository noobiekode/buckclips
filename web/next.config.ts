import type { NextConfig } from "next";

// A static export (ADR 0014): `buckclips serve` serves these files next to /api/v1,
// so there is no Node server at runtime and every fetch is client-side.
const config: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  poweredByHeader: false,
};

export default config;
