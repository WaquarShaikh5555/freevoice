/** @type {import('next').NextConfig} */
const staticExport = process.env.STATIC_EXPORT === 'true';
// Next.js blocks cross-origin HMR requests in development. Allow the local
// loopback address and the current Arena preview host without changing the
// production static export or browser API URLs.
const previewHost = process.env.E2B_SANDBOX_ID
  ? `3000-${process.env.E2B_SANDBOX_ID}.e2b.app`
  : null;
const allowedDevOrigins = [
  '127.0.0.1',
  ...(previewHost ? [previewHost] : []),
  ...(process.env.ALLOWED_DEV_ORIGINS?.split(',').map((origin) => origin.trim()).filter(Boolean) || []),
];

const nextConfig = {
  reactStrictMode: true,
  allowedDevOrigins,
  trailingSlash: true,
  skipTrailingSlashRedirect: true,
  agentRules: false,
  experimental: { agentUpgrade: false },
  ...(staticExport ? { output: 'export' } : {}),
  ...(!staticExport
    ? {
        async rewrites() {
          return [
            {
              source: '/api/moss/:path*',
              destination: `${process.env.CLONE_BACKEND_INTERNAL_URL || 'https://freevoice-clone.vercel.app'}/:path*`,
            },
            {
              source: '/api/:path*',
              destination: `${process.env.BACKEND_INTERNAL_URL || 'http://127.0.0.1:7860'}/:path*`,
            },
          ];
        },
      }
    : {}),
};

export default nextConfig;
