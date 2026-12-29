// "Analysing the market" screen shown while a signal is requested. It runs about 10 seconds: the steps tick off
// one by one and the request itself goes out near the end, so the entry timer of a fresh signal is not eaten
// by the animation.
import { Check } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

export const THINK_MS = 9500
const FIRE_AT_MS = 6500

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Runs fn after the "thinking" pause and resolves no earlier than THINK_MS after the start. */
export async function thinkThen<T>(fn: () => Promise<T>): Promise<T> {
  const t0 = Date.now()
  await sleep(FIRE_AT_MS)
  const out = await fn()
  const left = THINK_MS - (Date.now() - t0)
  if (left > 0) await sleep(left)
  return out
}

export function ThinkingCard({ steps, title = 'Анализируем рынок' }: { steps: string[]; title?: string }) {
  const [t, setT] = useState(0)
  const t0 = useRef(Date.now())
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { try { box.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }) } catch { /* old webviews */ } }, [])
  useEffect(() => {
    const id = setInterval(() => setT(Date.now() - t0.current), 120)
    return () => clearInterval(id)
  }, [])
  const per = THINK_MS / steps.length
  const current = Math.min(steps.length - 1, Math.floor(t / per))
  const progress = Math.min(1, t / THINK_MS)

  return (
    <div ref={box} className="rise overflow-hidden rounded-2xl bg-card shadow-[inset_0_0_0_1px_rgba(201,168,106,0.28)]" role="status" aria-live="polite">
      <div className="flex items-center gap-4 p-4">
        <div className="radar relative h-16 w-16 shrink-0 rounded-full shadow-[inset_0_0_0_1px_rgba(201,168,106,0.35)]">
          <span className="absolute inset-[22%] rounded-full shadow-[inset_0_0_0_1px_rgba(201,168,106,0.22)]" />
          <span className="radar-sweep absolute inset-0 rounded-full" />
          <span className="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent" />
          <span className="radar-blip absolute left-[64%] top-[30%] h-1.5 w-1.5 rounded-full bg-accent" />
        </div>
        <div className="min-w-0">
          <div className="text-[16px] font-semibold">{title}</div>
          <div className="mt-0.5 truncate text-[12.5px] text-accent">{steps[current]}…</div>
        </div>
      </div>
      <ul className="space-y-2 px-4 pb-4 text-[13px]">
        {steps.map((s, i) => (
          <li key={s} className={`flex items-center gap-2.5 transition-colors ${i < current ? 'text-ink/80' : i === current ? 'text-ink' : 'text-muted/60'}`}>
            <span className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full ${i < current ? 'bg-accent text-[#16120B]' : i === current ? 'shadow-[inset_0_0_0_1.5px_rgba(201,168,106,0.9)]' : 'shadow-[inset_0_0_0_1px_rgba(255,255,255,0.12)]'}`}>
              {i < current ? <Check className="h-3 w-3" strokeWidth={3} /> : i === current ? <span className="pulse-dot h-1.5 w-1.5 rounded-full bg-accent" /> : null}
            </span>
            {s}
          </li>
        ))}
      </ul>
      <div className="h-[3px] bg-white/[0.05]">
        <div className="h-full bg-accent transition-[width] duration-150 ease-linear" style={{ width: `${progress * 100}%` }} />
      </div>
    </div>
  )
}
