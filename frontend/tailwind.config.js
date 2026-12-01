/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#04060C',
        card: '#0A0F1E',
        card2: '#111833',
        line: '#1C2547',
        ink: '#F2F5FF',
        accent: { DEFAULT: '#3D7BFF', soft: 'rgba(61,123,255,0.14)', deep: '#2557D6' },
        profit: '#3DDC97',
        loss: '#FF5C6C',
        muted: '#8A93B2',
      },
      fontFamily: {
        sans: ['"Manrope Variable"', 'Manrope', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['"Manrope Variable"', 'system-ui', 'sans-serif'],
      },
      borderRadius: { xl2: '18px' },
      boxShadow: {
        lift: '0 1px 0 0 rgba(255,255,255,0.05) inset, 0 16px 40px -18px rgba(0,0,0,0.9), 0 0 40px -20px rgba(61,123,255,0.35)',
        glow: '0 0 0 1px rgba(91,146,255,0.45), 0 8px 28px -6px rgba(61,123,255,0.65)',
      },
    },
  },
  plugins: [],
}
