import type { Config } from 'tailwindcss';

// The credvert-landing-page palette. The values live in globals.css.
export default {
  content: ['./src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: 'var(--bg-canvas)',
        side: 'var(--bg-side)',
        raised: 'var(--bg-raised)',
        line: 'var(--border-subtle)',
        strong: 'var(--border-strong)',
        ink: 'var(--text-primary)',
        soft: 'var(--text-secondary)',
        muted: 'var(--text-muted)',
        gold: 'var(--gold-text)',
        'gold-dim': 'var(--gold-dim)',
        warn: 'var(--warn)',
        'warn-dim': 'var(--warn-dim)',
        good: 'var(--good)',
        'good-dim': 'var(--good-dim)',
        bad: 'var(--bad)',
      },
      boxShadow: { panel: 'var(--shadow)' },
      animation: { rise: 'rise 0.28s cubic-bezier(0.16, 1, 0.3, 1)' },
      fontFamily: {
        sans: ['var(--font-sans)', 'system-ui', 'sans-serif'],
        display: ['var(--font-display)', 'system-ui', 'sans-serif'],
      },
    },
  },
} satisfies Config;
