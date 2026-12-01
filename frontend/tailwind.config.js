/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#0E0F12',
        card: '#16181D',
        card2: '#1D2026',
        line: '#2A2E36',
        ink: '#ECEDEF',
        accent: { DEFAULT: '#E8893F', soft: 'rgba(232,137,63,0.12)', deep: '#B9662A' },
        profit: '#4CC38A',
        loss: '#EF6B65',
        muted: '#8B909A',
      },
      fontFamily: {
        sans: ['"Manrope Variable"', 'Manrope', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['"Manrope Variable"', 'system-ui', 'sans-serif'],
      },
      borderRadius: { xl2: '18px' },
      boxShadow: {
        lift: '0 1px 0 0 rgba(255,255,255,0.04) inset, 0 12px 32px -16px rgba(0,0,0,0.7)',
        glow: '0 0 0 1px rgba(232,137,63,0.35), 0 10px 30px -10px rgba(232,137,63,0.45)',
      },
    },
  },
  plugins: [],
}
