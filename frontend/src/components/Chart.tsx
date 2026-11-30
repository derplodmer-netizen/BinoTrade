// Lightweight SVG candlestick chart (no third-party chart library). Data = real candles from /market/candles.
import { useMemo } from 'react'

export type CandleRow = [number, number, number, number, number] // t, o, h, l, c

export function CandleChart({ candles, height = 180, markPrice }: { candles: CandleRow[]; height?: number; markPrice?: number | null }) {
  const view = useMemo(() => {
    const data = candles.slice(-80)
    if (data.length < 2) return null
    const hi = Math.max(...data.map((c) => c[2]))
    const lo = Math.min(...data.map((c) => c[3]))
    const pad = (hi - lo) * 0.08 || hi * 0.0005
    const top = hi + pad
    const bottom = lo - pad
    const W = 600
    const step = W / data.length
    const y = (v: number) => ((top - v) / (top - bottom)) * height
    return { data, y, step, W, last: data[data.length - 1][4], top, bottom }
  }, [candles, height])

  if (!view) return <div className="flex items-center justify-center text-[13px] text-muted" style={{ height }}>Нет данных графика</div>
  const { data, y, step, W, last } = view
  const bodyW = Math.max(1.5, step * 0.62)
  const lastY = y(markPrice ?? last)
  return (
    <svg viewBox={`0 0 ${W} ${height}`} className="w-full" style={{ height }} preserveAspectRatio="none" role="img" aria-label="График котировок">
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} x1={0} x2={W} y1={height * f} y2={height * f} stroke="#262A31" strokeWidth={1} strokeDasharray="3 5" />
      ))}
      {data.map((c, i) => {
        const [, o, h, l, cl] = c
        const up = cl >= o
        const color = up ? '#3FB68B' : '#E5605C'
        const x = i * step + step / 2
        const yo = y(o)
        const yc = y(cl)
        return (
          <g key={c[0]}>
            <line x1={x} x2={x} y1={y(h)} y2={y(l)} stroke={color} strokeWidth={1} />
            <rect x={x - bodyW / 2} y={Math.min(yo, yc)} width={bodyW} height={Math.max(1, Math.abs(yc - yo))} fill={color} rx={0.5} />
          </g>
        )
      })}
      <line x1={0} x2={W} y1={lastY} y2={lastY} stroke="#E0823D" strokeWidth={1} strokeDasharray="4 3" />
    </svg>
  )
}
