import type { Metadata, Viewport } from 'next';
import './globals.css';
import { Nav } from '@/components/Nav';
import { Footer } from '@/components/Footer';

export const metadata: Metadata = {
  title: {
    default: 'FreeVoice — Made By Waquar, An Eternalz Project',
    template: '%s · FreeVoice — Made By Waquar, An Eternalz Project',
  },
  description: 'Free, open-source text to speech and zero-shot voice cloning with MOSS-TTS-Nano.',
  icons: { icon: '/favicon.svg' },
};

export const viewport: Viewport = { width: 'device-width', initialScale: 1, themeColor: '#0b0c0e' };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="flex min-h-screen flex-col">
        <Nav />
        <main className="mx-auto min-h-[calc(100vh-73px)] w-full max-w-[1440px] flex-1 px-4 pb-16 pt-8 sm:px-6 lg:px-10 lg:pt-12">
          {children}
        </main>
        <Footer />
      </body>
    </html>
  );
}
