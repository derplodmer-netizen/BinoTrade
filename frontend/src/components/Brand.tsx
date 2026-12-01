// Brand mark: a candlestick inside a rounded square — the product in one glyph.
export function BrandMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <defs>
        <linearGradient id="bm" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#F4A262" />
          <stop offset="1" stopColor="#C9692B" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#bm)" />
      <path d="M11 7v4M11 21v4M21 9v3M21 22v3" stroke="#1A0F05" strokeWidth="2" strokeLinecap="round" />
      <rect x="8" y="11" width="6" height="10" rx="1.5" fill="#1A0F05" />
      <rect x="18" y="12" width="6" height="10" rx="1.5" fill="none" stroke="#1A0F05" strokeWidth="2" />
    </svg>
  )
}
