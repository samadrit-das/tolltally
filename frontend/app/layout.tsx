import type { Metadata, Viewport } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import { Analytics } from '@vercel/analytics/next';
import 'leaflet/dist/leaflet.css';
import './globals.css';
import { AppShell } from '@/components/layout/app-shell';
import { AppProviders } from '@/components/layout/providers';

const geistSans = Geist({ subsets: ['latin'], variable: '--font-geist-sans' });
const geistMono = Geist_Mono({ subsets: ['latin'], variable: '--font-geist-mono' });

export const metadata: Metadata = {
  title: {
    default: 'TollTally — Fleet toll analytics',
    template: '%s · TollTally',
  },
  description:
    'Explore fleet toll expenses, GPS-derived trips, and vehicle utilization.',
};

export const viewport: Viewport = {
  themeColor: '#7299e8',
  width: 'device-width',
  initialScale: 1,
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} bg-background`}>
      <body className="font-sans">
        <AppProviders>
          <AppShell>{children}</AppShell>
        </AppProviders>
        <Analytics />
      </body>
    </html>
  );
}
