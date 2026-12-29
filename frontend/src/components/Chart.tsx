// Lightweight SVG candlestick chart (no third-party chart library). Data = real candles from /market/candles.
import { useMemo } from 'react'

export type CandleRow = [number, number, number, number, number] // t, o, h, l, c

export type ChartLevels = { entry: number; stop: number; take: number }

export function CandleChart({ candles, height = 180, markPrice, levels }: { candles: CandleRow[]; height?: number; markPrice?: number | null; levels?: ChartLevels | null }) {
  const view = useMemo(() => {
    const data = candles.slice(-80)
    if (data.length < 2) return null
    const extra = levels ? [levels.entry, levels.stop, levels.take] : []
    const hi = Math.max(...data.map((c) => c[2]), ...extra)
    const lo = Math.min(...data.map((c) => c[3]), ...extra)
    const pad = (hi - lo) * 0.08 || hi * 0.0005
    const top = hi + pad
    const bottom = lo - pad
    const W = 600
    const step = W / data.length
    const y = (v: number) => ((top - v) / (top - bottom)) * height
    return { data, y, step, W, last: data[data.length - 1][4], top, bottom }
  }, [candles, height, levels])

  if (!view) return <div className="flex items-center justify-center text-[13px] text-muted" style={{ height }}>Нет данных графика</div>
  const { data, y, step, W, last } = view
  const bodyW = Math.max(1.5, step * 0.62)
  const lastY = y(markPrice ?? last)
  return (
    <svg viewBox={`0 0 ${W} ${height}`} className="w-full" style={{ height }} preserveAspectRatio="none" role="img" aria-label="График котировок">
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} x1={0} x2={W} y1={height * f} y2={height * f} stroke="#2A2826" strokeWidth={1} strokeDasharray="3 5" />
      ))}
      {data.map((c, i) => {
        const [, o, h, l, cl] = c
        const up = cl >= o
        const color = up ? '#7FB896' : '#D7766C'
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
      {levels ? (
        <>
          <rect x={0} width={W} y={Math.min(y(levels.entry), y(levels.take))} height={Math.abs(y(levels.take) - y(levels.entry))} fill="#7FB896" opacity={0.08} />
          <rect x={0} width={W} y={Math.min(y(levels.entry), y(levels.stop))} height={Math.abs(y(levels.stop) - y(levels.entry))} fill="#D7766C" opacity={0.08} />
          <line x1={0} x2={W} y1={y(levels.take)} y2={y(levels.take)} stroke="#7FB896" strokeWidth={1.2} strokeDasharray="5 4" />
          <line x1={0} x2={W} y1={y(levels.stop)} y2={y(levels.stop)} stroke="#D7766C" strokeWidth={1.2} strokeDasharray="5 4" />
          <line x1={0} x2={W} y1={y(levels.entry)} y2={y(levels.entry)} stroke="#C9A86A" strokeWidth={1.2} />
        </>
      ) : (
        <line x1={0} x2={W} y1={lastY} y2={lastY} stroke="#C9A86A" strokeWidth={1} strokeDasharray="4 3" />
      )}
    </svg>
  )
}
