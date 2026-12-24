/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: {
          950: '#05070a',
          900: '#0a0e14',
          850: '#0e131b',
          800: '#121924',
          700: '#1a2431',
          600: '#243244',
        },
        amber: { 400: '#fbbf24', 500: '#f59e0b', 600: '#d97706' },
        danger: { 400: '#f87171', 500: '#ef4444', 600: '#dc2626' },
        mint: { 400: '#34d399', 500: '#10b981' },
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      boxShadow: {
        panel: '0 1px 0 0 rgba(255,255,255,0.04) inset, 0 18px 40px -24px rgba(0,0,0,0.9)',
        alert: '0 0 0 1px rgba(239,68,68,0.35), 0 12px 40px -18px rgba(239,68,68,0.55)',
      },
      keyframes: {
        pulseRed: {
          '0%, 100%': { boxShadow: '0 0 0 0 rgba(239,68,68,0.45)' },
          '50%': { boxShadow: '0 0 0 10px rgba(239,68,68,0)' },
        },
        sweep: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(100%)' },
        },
        blink: { '0%, 100%': { opacity: 1 }, '50%': { opacity: 0.25 } },
        slideIn: {
          '0%': { opacity: 0, transform: 'translateY(-6px) scale(0.99)' },
          '100%': { opacity: 1, transform: 'translateY(0) scale(1)' },
        },
      },
      animation: {
        pulseRed: 'pulseRed 1.6s ease-out infinite',
        sweep: 'sweep 2.4s linear infinite',
        blink: 'blink 1.4s ease-in-out infinite',
        slideIn: 'slideIn 220ms ease-out both',
      },
    },
  },
  plugins: [],
}
