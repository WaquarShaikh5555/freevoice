/** @type {import('next').NextConfig} */
const staticExport = process.env.STATIC_EXPORT === 'true';

const nextConfig = {
  reactStrictMode: true,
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
              source: '/api/:path*',
              destination: `${process.env.BACKEND_INTERNAL_URL || 'http://127.0.0.1:7860'}/:path*`,
            },
          ];
        },
      }
    : {}),
};

export default nextConfig;
