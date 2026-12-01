import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Play, ShieldAlert, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, errorText, newIdempotencyKey } from '../lib/api'
import { dateTime, expiryLabel, money, pnlClass } from '../lib/format'
import type { MarketConfig } from '../lib/hooks'
import { confirmDialog, haptic } from '../lib/telegram'
import { useApp } from '../store/app'
import { AccountBadge, Button, Card, Field, Input, Notice, Stat, Toggle } from './ui'

type Session = {
  id: number; account: string; status: string; stake: string; expiry_sec: number; max_trades: number
  max_session_loss: string; trades_done: number; wins: number; losses: number; refunds: number; pnl: string
  stop_reason: string | null; stop_text: string | null; events: { ts: number; type: string; text: string }[]
  started_at: string | null; ends_at: string | null
}
type Preview = Record<string, any>

function ActiveSession({ s }: { s: Session }) {
  const qc = useQueryClient()
  const showToast = useApp((x) => x.showToast)
  const stop = useMutation({
    mutationFn: () => api(`/sessions/${s.id}/stop`, { method: 'POST' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['active-session'] }); showToast('Остановка: открытая сделка доиграет', 'info') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const done = s.wins + s.losses
  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 font-semibold">
          <span className="relative flex h-2.5 w-2.5"><span className="absolute h-full w-full animate-ping rounded-full bg-profit opacity-60" /><span className="relative h-2.5 w-2.5 rounded-full bg-profit" /></span>
          Автоторговля · сессия #{s.id}
        </div>
        <AccountBadge account={s.account} />
      </div>
      <div className="grid grid-cols-4 gap-2">
        <Stat label="Сделки" value={`${done}/${s.max_trades}`} />
        <Stat label="Win" value={s.wins} className="text-profit" />
        <Stat label="Loss" value={s.losses} className="text-loss" />
        <Stat label="Итог" value={money(s.pnl, true)} className={pnlClass(s.pnl)} />
      </div>
      <div className="text-[12px] text-muted">Ставка {money(s.stake)} · {expiryLabel(s.expiry_sec)} · до {dateTime(s.ends_at)}</div>
      <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg bg-card2 p-2 text-[12px]">
        {[...s.events].reverse().map((e, i) => (
          <div key={i} className="flex gap-2"><span className="shrink-0 font-mono text-muted">{new Date(e.ts * 1000).toLocaleTimeString('ru-RU')}</span><span>{e.text}</span></div>
        ))}
      </div>
      {s.status === 'running' ? (
        <Button variant="danger" full onClick={() => stop.mutate()} loading={stop.isPending}><Square className="h-4 w-4" /> Остановить сессию</Button>
      ) : (
        <Notice>Останавливается: открытая сделка доиграет, новых не будет.</Notice>
      )}
    </Card>
  )
}

// What a user has to do before automation can place trades on their Binodex account.
export function AutoTradeGuide() {
  const [open, setOpen] = useState(false)
  const steps: [string, string][] = [
    ['Зарегистрируйся по ссылке BinoTrade', 'Автоторговля работает только с аккаунтами Binodex, созданными по нашей реферальной ссылке.'],
    ['Подключи аккаунт в приложении', 'Профиль → «Подключение Binodex»: введи e-mail аккаунта и код из письма. Это и есть подключение по API: ключ доступа выдаёт Binodex, он хранится на сервере в зашифрованном виде. Пароль и отдельный API-ключ вводить не нужно.'],
    ['Выбери счёт', 'По умолчанию торговля идёт на демо-счёте. Чтобы торговать реальными деньгами, включи реальный счёт в профиле и задай лимит.'],
    ['Пополни токены', 'Запуск сессии стоит токены. Их дают за пополнение счёта и приглашения — см. вкладку Tokens.'],
    ['Настрой и запусти сессию', 'Пара, время сделки, фиксированная ставка, лимиты убытка и количество сделок. Перед запуском увидишь сводку и подтвердишь её.'],
  ]
  return (
    <Card className="space-y-3">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center justify-between text-left">
        <span className="text-[15px] font-bold">Как подключить автоторговлю</span>
        <ChevronDown className={`h-5 w-5 text-muted transition ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <ol className="space-y-3">
          {steps.map(([t, d], i) => (
            <li key={t} className="flex gap-3">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-[13px] font-extrabold text-accent">{i + 1}</span>
              <div><div className="text-[14px] font-bold">{t}</div><p className="mt-0.5 text-[12.5px] leading-relaxed text-muted">{d}</p></div>
            </li>
          ))}
        </ol>
      )}
    </Card>
  )
}

export function AutoTradePanel({ cfg, assetId, expiry, enabled, killSwitch }: {
  cfg: MarketConfig; assetId: number | null; expiry: number; enabled: boolean; killSwitch: boolean
}) {
  const qc = useQueryClient()
  const account = useApp((s) => s.account)
  const showToast = useApp((s) => s.showToast)
  const active = useQuery({
    queryKey: ['active-session'],
    queryFn: () => api<{ session: Session | null }>('/sessions/active'),
    refetchInterval: (q) => (q.state.data?.session ? 3000 : 15000),
  })
  const defaults = useQuery({ queryKey: ['trading-settings'], queryFn: () => api<any>('/trading/settings') })
  const [form, setForm] = useState({ stake: '1', max_trades: '10', max_session_loss: '10', budget: '20', duration_min: '30' })
  const [preview, setPreview] = useState<Preview | null>(null)
  const [realOk, setRealOk] = useState(false)
  const keyRef = useRef<string>(newIdempotencyKey())
  const lastSession = useRef<number | null>(null)

  useEffect(() => {
    const d = defaults.data
    if (d) setForm({ stake: d.stake, max_trades: String(d.max_trades), max_session_loss: d.max_session_loss,
                     budget: d.budget, duration_min: String(d.duration_min) })
  }, [defaults.data])

  // report when a session ends while the screen is open
  useEffect(() => {
    const s = active.data?.session
    if (s) lastSession.current = s.id
    else if (lastSession.current) {
      qc.invalidateQueries({ queryKey: ['balance'] })
      qc.invalidateQueries({ queryKey: ['me'] })
      showToast('Сессия завершена — отчёт отправлен в бот', 'info')
      lastSession.current = null
    }
  }, [active.data, qc, showToast])

  const body = () => ({
    account, stake: form.stake, expiry_sec: expiry, max_trades: Number(form.max_trades), max_session_loss: form.max_session_loss,
    budget: form.budget, duration_min: Number(form.duration_min), assets: assetId ? [assetId] : [], scanner: assetId === null,
    real_confirmed: realOk,
  })
  const check = useMutation({
    mutationFn: () => api<Preview>('/trading/sessions/preview', { body: body() }),
    onSuccess: (p) => { setPreview(p); setRealOk(false); keyRef.current = newIdempotencyKey() },
    onError: (e) => showToast(e instanceof ApiError && e.details?.length ? e.details.join('. ') : errorText(e), 'error'),
  })
  const start = useMutation({
    mutationFn: () => api<Session>('/trading/sessions', { body: body(), idempotencyKey: keyRef.current }),
    onSuccess: () => {
      haptic('success'); setPreview(null)
      qc.invalidateQueries({ queryKey: ['active-session'] }); qc.invalidateQueries({ queryKey: ['me'] })
      showToast('Сессия запущена', 'ok')
    },
    onError: (e) => showToast(errorText(e), 'error'),
  })

  if (!enabled) return <Notice kind="warn">Автоторговля отключена администратором.</Notice>
  if (cfg.kill_switch) return <Notice kind="danger">Торговля временно остановлена администратором.</Notice>
  if (active.data?.session) return <ActiveSession s={active.data.session} />
  if (killSwitch) return <Notice kind="warn">Включён личный стоп торговли. Выключи его в профиле, чтобы запускать сессии.</Notice>

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value.replace(',', '.') })

  if (preview) {
    const real = preview.account === 'real'
    return (
      <Card className="space-y-3">
        <div className="text-[16px] font-bold">Подтверждение запуска</div>
        <div className="grid grid-cols-2 gap-3 text-[13px]">
          <Stat label="Счёт" value={preview.account_title} className={real ? 'text-loss' : ''} />
          <Stat label="Баланс" value={money(preview.balance)} />
          <Stat label="Ставка (фикс.)" value={money(preview.stake)} />
          <Stat label="Экспирация" value={expiryLabel(preview.expiry_sec)} />
          <Stat label="Макс. сделок" value={preview.max_trades} />
          <Stat label="Длительность" value={`${preview.duration_min} мин`} />
          <Stat label="Лимит убытка сессии" value={money(preview.max_session_loss)} />
          <Stat label="Дневной лимит убытка" value={money(preview.max_daily_loss)} />
          <Stat label="Мин. выплата" value={`${preview.min_payout}%`} />
          <Stat label="Стоимость" value={`${preview.token_cost} ток.`} />
        </div>
        <div className="text-[12px] text-muted">
          Активы: {preview.scanner ? `сканер (${preview.assets.length} доступно сейчас)` : preview.assets.map((a: any) => `${a.symbol} ${a.payout}%`).join(', ')}
          {' · '}мартингейл: нет
        </div>
        {real && (
          <>
            <Notice kind="danger">{preview.real_warning}</Notice>
            <Toggle checked={realOk} onChange={setRealOk} label="Я понимаю, что торгую реальными деньгами" />
          </>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" onClick={() => setPreview(null)}>Изменить</Button>
          <Button loading={start.isPending} disabled={real && !realOk}
            onClick={async () => { if (!real || (await confirmDialog('Запустить автоторговлю на реальном счёте?'))) start.mutate() }}>
            <Play className="h-4 w-4" /> Запустить
          </Button>
        </div>
      </Card>
    )
  }

  return (
    <Card className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        <Field label="Ставка, USD" hint={`${cfg.min_stake}–${cfg.max_stake}`}><Input inputMode="decimal" value={form.stake} onChange={set('stake')} /></Field>
        <Field label="Макс. сделок" hint={`до ${cfg.max_trades_per_session}`}><Input inputMode="numeric" value={form.max_trades} onChange={set('max_trades')} /></Field>
        <Field label="Лимит убытка сессии" hint={`до $${cfg.max_session_loss}`}><Input inputMode="decimal" value={form.max_session_loss} onChange={set('max_session_loss')} /></Field>
        <Field label="Бюджет сессии, USD"><Input inputMode="decimal" value={form.budget} onChange={set('budget')} /></Field>
        <Field label="Длительность, мин" hint={`до ${Math.floor(cfg.max_session_duration / 60)}`}><Input inputMode="numeric" value={form.duration_min} onChange={set('duration_min')} /></Field>
        <Field label="Режим выбора актива"><div className="flex h-11 items-center text-[13px] text-muted">{assetId === null ? 'Сканер' : 'Выбранный актив'}</div></Field>
      </div>
      <div className="flex items-start gap-2 rounded-lg bg-card2 p-3 text-[12px] text-muted">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
        Фиксированная ставка, без мартингейла. Сессия остановится по лимиту сделок, убытка, времени, при ошибке брокера или вашей команде.
      </div>
      <Button full onClick={() => check.mutate()} loading={check.isPending} disabled={!account}>Проверить и запустить</Button>
    </Card>
  )
}
