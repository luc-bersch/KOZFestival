import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

const nextConfig: NextConfig = {
  // These ship native (.node) binaries — bundling them normally makes
  // Turbopack lose track of the platform-specific binding, so they must
  // be required directly from node_modules at runtime instead.
  serverExternalPackages: ["@napi-rs/canvas", "pdfjs-dist", "pdfkit", "tesseract.js"],
};

export default withNextIntl(nextConfig);
