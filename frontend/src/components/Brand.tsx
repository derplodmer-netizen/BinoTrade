// Brand mark: a candlestick inside a rounded square — the product in one glyph.
export function BrandMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect x="0.5" y="0.5" width="31" height="31" rx="8" fill="#141312" stroke="#C9A86A" strokeOpacity="0.55" />
      <path d="M11 7v4M11 21v4M21 9v3M21 22v3" stroke="#C9A86A" strokeWidth="2" strokeLinecap="round" />
      <rect x="8" y="11" width="6" height="10" rx="1.5" fill="#C9A86A" />
      <rect x="18" y="12" width="6" height="10" rx="1.5" fill="none" stroke="#C9A86A" strokeWidth="2" />
    </svg>
  )
}
