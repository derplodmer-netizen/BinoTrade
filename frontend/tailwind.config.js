/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#07090F',
        card: '#0E121C',
        card2: '#161B28',
        line: '#232A3A',
        ink: '#EEF1F7',
        accent: { DEFAULT: '#4C7DFF', soft: 'rgba(76,125,255,0.13)', deep: '#3463E0' },
        profit: '#2FD089',
        loss: '#FF5D6E',
        muted: '#7D869C',
      },
      fontFamily: {
        sans: ['"Manrope Variable"', 'Manrope', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['"Manrope Variable"', 'system-ui', 'sans-serif'],
      },
      borderRadius: { xl2: '18px' },
      boxShadow: {
        lift: '0 1px 0 0 rgba(255,255,255,0.04) inset',
        glow: '0 6px 20px -8px rgba(76,125,255,0.55)',
      },
    },
  },
  plugins: [],
}
