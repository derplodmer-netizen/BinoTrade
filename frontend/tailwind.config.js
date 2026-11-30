/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#0B0C0E',
        card: '#15171B',
        card2: '#1C1F24',
        line: '#262A31',
        accent: { DEFAULT: '#E0823D', soft: 'rgba(224,130,61,0.12)' },
        profit: '#3FB68B',
        loss: '#E5605C',
        muted: '#8A8F98',
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      borderRadius: { xl2: '14px' },
    },
  },
  plugins: [],
}
