/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#0B0B0C',
        card: '#131313',
        card2: '#1A1A1A',
        line: '#2A2826',
        ink: '#EDE9E2',
        accent: { DEFAULT: '#C9A86A', soft: 'rgba(201,168,106,0.12)', deep: '#A88A52' },
        profit: '#7FB896',
        loss: '#D7766C',
        muted: '#8D877E',
      },
      fontFamily: {
        sans: ['"Manrope Variable"', 'Manrope', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['"Manrope Variable"', 'system-ui', 'sans-serif'],
      },
      borderRadius: { xl2: '18px' },
      boxShadow: {
        lift: '0 1px 0 0 rgba(255,255,255,0.04) inset',
        glow: '0 6px 20px -10px rgba(201,168,106,0.45)',
      },
    },
  },
  plugins: [],
}
