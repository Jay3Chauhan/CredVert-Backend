import type { Metadata, Viewport } from 'next';
import { Outfit, Plus_Jakarta_Sans } from 'next/font/google';
import './globals.css';

const sans = Plus_Jakarta_Sans({ subsets: ['latin'], variable: '--font-sans' });
const display = Outfit({ subsets: ['latin'], variable: '--font-display' });

export const metadata: Metadata = {
  title: 'credVert. Assistant',
  description: 'Ask about Indian credit cards.',
  icons: '/favicon.png',
  robots: { index: false }, // A test build. Remove this if it goes public.
};

export const viewport: Viewport = { width: 'device-width', initialScale: 1 };

// Runs before the first paint, so the page never flashes the wrong theme.
const THEME = `try{var t=localStorage.getItem('credvert_theme')}catch(e){}
document.documentElement.dataset.theme=t||(matchMedia('(prefers-color-scheme: light)').matches?'light':'dark')`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-IN" className={`${sans.variable} ${display.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME }} />
      </head>
      {/* Browser extensions such as Grammarly add attributes to the body. */}
      <body className="font-sans" suppressHydrationWarning>
        {children}
      </body>
    </html>
  );
}
