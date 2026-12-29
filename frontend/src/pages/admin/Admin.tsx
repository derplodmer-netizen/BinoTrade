// Admin Dashboard. Access and every action are checked on the server (roles OWNER / ADMIN / SUPPORT);
// the UI only hides what the role cannot do. Every change asks for a reason and lands in the audit log.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertOctagon, ChevronLeft, Copy, Plus, Save, Search, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Badge, Button, Card, Empty, ErrorState, Field, Input, Loading, Notice, SectionTitle, Segmented, Stat, Toggle } from '../../components/ui'
import { api, errorText, newIdempotencyKey } from '../../lib/api'
import { dateTime, money, pnlClass } from '../../lib/format'
import { AssetPicker, type Asset } from '../../components/AssetPicker'
import { useConfig } from '../../lib/hooks'
import { confirmDialog } from '../../lib/telegram'
import { ExpiryGrid, expiryCode } from '../Options'
import { useApp } from '../../store/app'

type Tab = 'overview' | 'users' | 'managed' | 'trading' | 'education' | 'system' | 'audit'

function useAdmin<T = any>(key: unknown[], path: string, enabled = true) {
  return useQuery({ queryKey: ['admin', ...key], queryFn: () => api<T>(`/admin${path}`), enabled })
}

function askReason(label = 'Причина изменения'): Promise<string | null> {
  return useApp.getState().ask(label)
}

// ------------------------------------------------------------------ overview
function Overview() {
  const q = useAdmin(['overview'], '/overview')
  const partner = useAdmin(['partner'], '/partner/stats')
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  const d = q.data
  return (
    <div className="space-y-3">
      {d.kill_switch && <Notice kind="danger">Глобальный стоп торговли ВКЛЮЧЁН</Notice>}
      <div className="grid grid-cols-2 gap-2">
        <Card><Stat label="Пользователи" value={`${d.users} (+${d.new_today})`} /></Card>
        <Card><Stat label="Подключили брокера" value={d.broker_linked} /></Card>
        <Card><Stat label="Активные сессии" value={d.active_sessions} /></Card>
        <Card><Stat label="Сделки сегодня" value={Object.entries(d.trades_today).map(([k, v]) => `${k}:${v}`).join(' ') || '0'} /></Card>
        <Card><Stat label="Токенов выдано" value={d.tokens_issued} /></Card>
        <Card><Stat label="Токенов потрачено" value={d.tokens_spent} /></Card>
      </div>
      <div className="text-[12px] text-muted">Режим: {d.mode} · AUTO TRADE {d.auto_trading ? 'вкл' : 'выкл'} · REAL {d.real_trading ? 'вкл' : 'выкл'}</div>
      {partner.data && (
        <>
          <SectionTitle>Партнёрская статистика Binodex</SectionTitle>
          <Card className="grid grid-cols-3 gap-3">
            <Stat label="Клики" value={partner.data.overall.clicks ?? '—'} />
            <Stat label="Регистрации" value={partner.data.overall.registrations ?? '—'} />
            <Stat label="FTD" value={partner.data.overall.FTD ?? '—'} />
            <Stat label="Депозитов" value={partner.data.overall.depositsCount ?? '—'} />
            <Stat label="Сегодня рег." value={partner.data.today.registrations ?? '—'} />
            <Stat label="Сегодня трейдеров" value={partner.data.today.traders ?? '—'} />
          </Card>
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ users
function UserDetail({ id, perms, onBack }: { id: number; perms: string[]; onBack: () => void }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const q = useAdmin(['user', id], `/users/${id}`)
  const [amount, setAmount] = useState('')
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body: unknown }) => api(`/admin${path}`, { body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['admin'] }); showToast('Готово', 'ok') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const positions = useMutation({ mutationFn: () => api<any>(`/admin/users/${id}/positions`), onError: (e) => showToast(errorText(e), 'error') })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  const u = q.data
  const tokenOp = async (op: 'credit' | 'debit') => {
    const n = parseInt(amount, 10)
    const reason = await askReason(op === 'credit' ? 'Причина начисления' : 'Причина списания')
    if (!n || n <= 0 || !reason) return
    act.mutate({ path: `/users/${id}/tokens`, body: { op, amount: n, reason, request_key: newIdempotencyKey() } })
  }
  return (
    <div className="space-y-3">
      <button onClick={onBack} className="flex items-center gap-1 text-[13px] text-muted"><ChevronLeft className="h-4 w-4" /> Пользователи</button>
      <Card className="space-y-1 text-[13px]">
        <div className="text-[16px] font-bold">{u.first_name ?? ''} {u.username && `@${u.username}`}</div>
        <div className="text-muted">ID {u.id} · роль {u.role} · с {dateTime(u.registered_at)}</div>
        <div>Токены: <b>{u.tokens}</b> · Binodex: {u.broker ? `${u.broker.status} (#${u.broker.external_user_id}, ${u.broker.method})` : 'не подключён'}</div>
        {u.blocked && <Notice kind="danger">Заблокирован: {u.block_reason}</Notice>}
      </Card>
      {perms.includes('tokens.credit') && (
        <Card className="space-y-2">
          <Field label="Токены"><Input inputMode="numeric" placeholder="Количество" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
          <div className="grid grid-cols-2 gap-2">
            <Button variant="secondary" onClick={() => tokenOp('credit')}><Plus className="h-4 w-4" /> Начислить</Button>
            {perms.includes('tokens.debit') && <Button variant="danger" onClick={() => tokenOp('debit')}>Списать</Button>}
          </div>
        </Card>
      )}
      <div className="grid grid-cols-2 gap-2">
        {perms.includes('users.block') && (
          <Button variant={u.blocked ? 'secondary' : 'danger'} onClick={async () => { const r = await askReason(); if (r) act.mutate({ path: `/users/${id}/block`, body: { blocked: !u.blocked, reason: r } }) }}>
            {u.blocked ? 'Разблокировать' : 'Заблокировать'}
          </Button>
        )}
        {perms.includes('users.kill_switch') && (
          <Button variant="secondary" onClick={async () => { const r = await askReason(); if (r) act.mutate({ path: `/users/${id}/kill-switch`, body: { on: !u.kill_switch, reason: r } }) }}>
            {u.kill_switch ? 'Снять личный стоп' : 'Личный стоп'}
          </Button>
        )}
      </div>
      {perms.includes('support.positions') && u.broker && (
        <Button variant="ghost" full onClick={() => positions.mutate()} loading={positions.isPending}>Открытые позиции (Partner API)</Button>
      )}
      {positions.data && (
        <Card className="font-mono text-[11px] text-muted">
          {positions.data.attributed ? <pre className="whitespace-pre-wrap">{JSON.stringify(positions.data.positions, null, 2)}</pre> : 'Трейдер не закреплён за партнёром'}
        </Card>
      )}
      <SectionTitle>Статистика DEMO / REAL</SectionTitle>
      <Card className="grid grid-cols-2 gap-3">
        {(['demo', 'real'] as const).map((a) => (
          <Stat key={a} label={a.toUpperCase()} value={`${u.stats[a].total.trades} · ${money(u.stats[a].total.pnl, true)}`} className={pnlClass(u.stats[a].total.pnl)} />
        ))}
      </Card>
      <SectionTitle>Сессии</SectionTitle>
      {u.sessions.length === 0 ? <Empty title="Сессий нет" /> : u.sessions.map((s: any) => (
        <Card key={s.id} className="flex justify-between py-2.5 text-[13px]"><span>#{s.id} {s.account} · {s.stop_text ?? s.status}</span><span className={pnlClass(s.pnl)}>{money(s.pnl, true)}</span></Card>
      ))}
    </div>
  )
}

function CopyId({ value, label }: { value: number | string; label: string }) {
  const showToast = useApp((st) => st.showToast)
  return (
    <span role="button" tabIndex={0} onClick={(e) => {
      e.stopPropagation()
      navigator.clipboard?.writeText(String(value)).then(() => showToast(`${label} скопирован`, 'ok'), () => {})
    }} className="inline-flex items-center gap-1 rounded-md bg-white/[0.05] px-1.5 py-0.5 font-mono text-[11.5px] text-ink/80 hover:text-ink">
      {label} {value}<Copy className="h-3 w-3 text-muted" />
    </span>
  )
}

function Users({ perms }: { perms: string[] }) {
  const showToast = useApp((st) => st.showToast)
  const [q, setQ] = useState('')
  const [search, setSearch] = useState('')
  const [pages, setPages] = useState(1)
  const [open, setOpen] = useState<number | null>(null)
  const list = useAdmin(['users', search, pages], `/users?limit=${50 * pages}${search ? `&q=${encodeURIComponent(search)}` : ''}`)
  const exportCsv = useMutation({
    mutationFn: () => api<{ rows: number }>('/admin/users/export-to-chat', { method: 'POST' }),
    onSuccess: (r) => showToast(`Файл с ${r.rows} пользователями отправлен тебе в бот`, 'ok'),
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (open !== null) return <UserDetail id={open} perms={perms} onBack={() => setOpen(null)} />
  const items: any[] = list.data?.items ?? []
  const total: number | undefined = list.data?.total
  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <Input placeholder="Telegram ID, Binodex ID, @username или имя" value={q} onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && (setPages(1), setSearch(q))} />
        <Button variant="secondary" onClick={() => { setPages(1); setSearch(q) }}><Search className="h-4 w-4" /></Button>
      </div>
      <div className="flex items-center justify-between px-0.5">
        <span className="text-[13px] text-muted">{total !== undefined ? `${search ? 'Найдено' : 'Всего пользователей бота'}: ${total}` : ' '}</span>
        <button onClick={() => exportCsv.mutate()} disabled={exportCsv.isPending}
          className="text-[13px] font-semibold text-accent disabled:opacity-40">{exportCsv.isPending ? 'Отправляю…' : 'Выгрузить в CSV'}</button>
      </div>
      {list.isLoading && !list.data ? <Loading /> : list.isError ? <ErrorState error={list.error} /> : (
        <Card className="divide-y divide-line py-1">
          {items.map((u: any) => (
            <button key={u.id} onClick={() => setOpen(u.id)} className="flex w-full items-start justify-between gap-3 py-3 text-left">
              <div className="min-w-0 space-y-1">
                <div className="truncate text-[14.5px] font-semibold">
                  {u.username ? <span>@{u.username}</span> : <span className="text-muted">без username</span>}
                  {u.first_name && <span className="ml-1.5 font-normal text-muted">{u.first_name}</span>}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <CopyId label="TG" value={u.id} />
                  {u.binodex_id ? <CopyId label="BDX" value={u.binodex_id} /> : <span className="text-[11.5px] text-muted">Binodex не подключён</span>}
                </div>
                <div className="text-[11.5px] text-muted">с {dateTime(u.registered_at)}{u.last_seen_at ? ` · был ${dateTime(u.last_seen_at)}` : ''}</div>
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1.5">
                {u.blocked && <Badge className="bg-loss/15 text-loss">бан</Badge>}
                <span className="text-[13px] tabular-nums text-muted">{u.tokens} ток.</span>
              </div>
            </button>
          ))}
        </Card>
      )}
      {total !== undefined && items.length < total && (
        <Button variant="secondary" full onClick={() => setPages(pages + 1)} loading={list.isFetching}>Показать ещё</Button>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ trading & risk settings
const NUM_FIELDS: [string, string, 'dec' | 'int'][] = [
  ['min_asset_payout', 'Мин. выплата актива, %', 'int'], ['max_stake', 'Макс. ставка, USD', 'dec'],
  ['max_daily_loss', 'Макс. дневной убыток, USD', 'dec'], ['max_session_loss', 'Макс. убыток сессии, USD', 'dec'],
  ['max_trades_per_session', 'Макс. сделок за сессию', 'int'], ['max_session_duration', 'Макс. длительность сессии, с', 'int'],
  ['max_balance_share', 'Макс. доля баланса на сделку (0–1)', 'dec'], ['min_trade_interval_sec', 'Мин. интервал между сделками, с', 'int'],
  ['signal_decision_window', 'Окно решения сигнала, с', 'int'], ['welcome_tokens', 'Стартовые токены', 'int'],
  ['referral_tokens', 'Реферальный бонус, ток.', 'int'], ['signal_token_cost', 'Цена сигнала, ток.', 'int'],
  ['auto_trade_token_cost', 'Цена сессии AUTO TRADE, ток.', 'int'], ['deposit_bonus_tokens', 'Бонус за депозит, ток.', 'int'], ['deposit_tokens_per_usd', 'Токенов за $1 депозита', 'int'],
]
const SWITCHES: [string, string][] = [
  ['auto_trading_enabled', 'AUTO TRADE'], ['signal_mode_enabled', 'SIGNAL MODE'], ['real_trading_enabled', 'Торговля REAL'],
  ['scanner_enabled', 'Сканер'], ['referral_enabled', 'Реферальная программа'], ['paid_lessons_enabled', 'Платные уроки'],
]

function Trading({ perms }: { perms: string[] }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const q = useAdmin(['settings'], '/settings')
  const sessions = useAdmin(['sessions'], '/sessions')
  const [draft, setDraft] = useState<Record<string, string>>({})
  const save = useMutation({
    mutationFn: ({ key, value, reason }: { key: string; value: unknown; reason?: string | null }) =>
      api(`/admin/settings/${key}`, { method: 'PUT', body: { value, reason } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['admin'] }); qc.invalidateQueries({ queryKey: ['config'] }); showToast('Сохранено', 'ok') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const kill = useMutation({
    mutationFn: (body: { on: boolean; reason: string }) => api<any>('/admin/kill-switch', { body }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['admin'] }); showToast(r.global_kill_switch ? `Стоп включён, сессий: ${r.sessions_stopping}` : 'Стоп выключен', 'info') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  const eff = q.data.effective
  const ceil = q.data.env_ceilings
  const canEdit = perms.includes('trading.settings')
  return (
    <div className="space-y-3">
      {perms.includes('trading.kill_switch') && (
        <Button full variant={eff.global_kill_switch ? 'secondary' : 'danger'}
          onClick={async () => { const reason = await askReason('Причина'); if (reason && await confirmDialog(eff.global_kill_switch ? 'Снять глобальный стоп?' : 'Остановить ВСЮ автоматическую торговлю?')) kill.mutate({ on: !eff.global_kill_switch, reason }) }}>
          <AlertOctagon className="h-4 w-4" /> {eff.global_kill_switch ? 'Снять глобальный стоп' : 'ГЛОБАЛЬНЫЙ СТОП'}
        </Button>
      )}
      <Card>
        {SWITCHES.map(([k, label]) => (
          <Toggle key={k} checked={Boolean(eff[k])} disabled={!canEdit || (k === 'real_trading_enabled' && !perms.includes('trading.real_switch'))}
            onChange={async (v) => { const r = await askReason(); if (r) save.mutate({ key: k, value: v, reason: r }) }}
            label={<span>{label}{k in ceil && ceil[k] === false && <span className="ml-2 text-[11px] text-muted">(запрещено в ENV)</span>}</span>} />
        ))}
      </Card>
      <Notice>Значения ENV — верхний предел. Здесь лимиты можно только ужесточить.</Notice>
      <Card className="space-y-3">
        {NUM_FIELDS.map(([k, label, kind]) => (
          <Field key={k} label={`${label} · сейчас ${eff[k]}${ceil[k] !== undefined ? ` · предел ENV ${ceil[k]}` : ''}`}>
            <div className="flex gap-2">
              <Input inputMode="decimal" value={draft[k] ?? ''} placeholder={String(eff[k])} disabled={!canEdit} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
              <Button variant="secondary" disabled={!canEdit || !draft[k]} onClick={async () => {
                const v = kind === 'int' ? parseInt(draft[k], 10) : draft[k]
                save.mutate({ key: k, value: v, reason: await askReason() })
              }}><Save className="h-4 w-4" /></Button>
            </div>
          </Field>
        ))}
        <Field label={`Экспирации, сек · сейчас ${eff.allowed_expiries.join(', ')}`}>
          <div className="flex gap-2">
            <Input value={draft.allowed_expiries ?? ''} placeholder="60,120,180,300" disabled={!canEdit} onChange={(e) => setDraft({ ...draft, allowed_expiries: e.target.value })} />
            <Button variant="secondary" disabled={!canEdit || !draft.allowed_expiries} onClick={async () => save.mutate({
              key: 'allowed_expiries', value: draft.allowed_expiries.split(',').map((x) => parseInt(x, 10)).filter(Boolean), reason: await askReason() })}><Save className="h-4 w-4" /></Button>
          </div>
        </Field>
        <Field label={`Отключённые активы (asset_id) · ${eff.disabled_assets.length ? eff.disabled_assets.join(', ') : 'нет'}`}>
          <div className="flex gap-2">
            <Input value={draft.disabled_assets ?? ''} placeholder="1605169136, 210684974" disabled={!canEdit} onChange={(e) => setDraft({ ...draft, disabled_assets: e.target.value })} />
            <Button variant="secondary" disabled={!canEdit || draft.disabled_assets === undefined} onClick={async () => save.mutate({
              key: 'disabled_assets', value: draft.disabled_assets.split(',').map((x) => x.trim()).filter(Boolean), reason: await askReason() })}><Save className="h-4 w-4" /></Button>
          </div>
        </Field>
      </Card>
      <SectionTitle>Активные сессии</SectionTitle>
      {(sessions.data?.items ?? []).length === 0 ? <Empty title="Нет активных сессий" /> : sessions.data.items.map((s: any) => (
        <Card key={s.id} className="flex justify-between py-2.5 text-[13px]">
          <span>#{s.id} · user {s.user_id} · {s.account} · {s.trades_done}/{s.max_trades}</span>
          <span className={pnlClass(s.pnl)}>{money(s.pnl, true)}</span>
        </Card>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ education editor
function EducationAdmin() {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [cat, setCat] = useState<number | null>(null)
  const [course, setCourse] = useState<number | null>(null)
  const [edit, setEdit] = useState<any | null>(null)
  const kind = course ? 'lessons' : cat ? 'courses' : 'categories'
  const parent = course ?? cat
  const list = useAdmin(['edu', kind, parent], `/education/${kind}${parent ? `?parent_id=${parent}` : ''}`)
  const save = useMutation({
    mutationFn: (item: any) => api(`/admin/education/${kind}${item.id ? `/${item.id}` : ''}`, { method: item.id ? 'PUT' : 'POST', body: item }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['admin', 'edu'] }); setEdit(null); showToast('Сохранено', 'ok') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const del = useMutation({
    mutationFn: (id: number) => api(`/admin/education/${kind}/${id}`, { method: 'DELETE' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin', 'edu'] }),
  })
  const move = useMutation({
    mutationFn: (ids: number[]) => api(`/admin/education/${kind}/reorder`, { body: { ids } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin', 'edu'] }),
  })
  const blank = kind === 'categories' ? { title: '', sort: 100, is_published: false }
    : kind === 'courses' ? { category_id: cat, title: '', description: '', cover_url: null, sort: 100, token_cost: 0, is_published: false }
    : { course_id: course, title: '', body: '', youtube: '', video_url: null, images: [], sort: 100, is_published: false }

  if (edit) {
    const set = (k: string, v: unknown) => setEdit({ ...edit, [k]: v })
    return (
      <Card className="space-y-3">
        <Field label="Название"><Input value={edit.title} onChange={(e) => set('title', e.target.value)} /></Field>
        {kind === 'courses' && <>
          <Field label="Описание"><textarea className="min-h-20 w-full rounded-xl border border-line bg-card2 p-3 text-[14px]" value={edit.description} onChange={(e) => set('description', e.target.value)} /></Field>
          <Field label="Обложка (https)"><Input value={edit.cover_url ?? ''} onChange={(e) => set('cover_url', e.target.value || null)} /></Field>
          <Field label="Цена в токенах (0 — бесплатно)"><Input inputMode="numeric" value={edit.token_cost} onChange={(e) => set('token_cost', parseInt(e.target.value, 10) || 0)} /></Field>
        </>}
        {kind === 'lessons' && <>
          <Field label="Текст (markdown: **жирный**, # заголовок, - список)"><textarea className="min-h-40 w-full rounded-xl border border-line bg-card2 p-3 text-[14px]" value={edit.body} onChange={(e) => set('body', e.target.value)} /></Field>
          <Field label="YouTube (ссылка или id — только встраивание)"><Input value={edit.youtube ?? edit.youtube_id ?? ''} onChange={(e) => set('youtube', e.target.value)} /></Field>
          <Field label="Видео (https, mp4)"><Input value={edit.video_url ?? ''} onChange={(e) => set('video_url', e.target.value || null)} /></Field>
          <Field label="Изображения (https, через запятую)"><Input value={(edit.images ?? []).join(', ')} onChange={(e) => set('images', e.target.value.split(',').map((x: string) => x.trim()).filter(Boolean))} /></Field>
        </>}
        <Toggle checked={edit.is_published} onChange={(v) => set('is_published', v)} label="Опубликовано" />
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" onClick={() => setEdit(null)}>Отмена</Button>
          <Button loading={save.isPending} onClick={() => {
            const { id, deleted_at, updated_at, created_at, youtube_id, ...rest } = edit
            save.mutate({ ...rest, ...(kind === 'lessons' ? { youtube: edit.youtube ?? youtube_id ?? null } : {}), id })
          }}>Сохранить</Button>
        </div>
      </Card>
    )
  }
  const items: any[] = list.data?.items ?? []
  return (
    <div className="space-y-3">
      {(cat || course) && <button onClick={() => (course ? setCourse(null) : setCat(null))} className="flex items-center gap-1 text-[13px] text-muted"><ChevronLeft className="h-4 w-4" /> Назад</button>}
      <Button full variant="secondary" onClick={() => setEdit(blank)}><Plus className="h-4 w-4" /> {kind === 'categories' ? 'Категория' : kind === 'courses' ? 'Курс' : 'Урок'}</Button>
      {list.isLoading ? <Loading /> : items.length === 0 ? <Empty title="Пусто" /> : items.map((it, i) => (
        <Card key={it.id} className="flex items-center gap-2 py-2.5">
          <button className="flex-1 text-left text-[14px]" onClick={() => (kind === 'categories' ? setCat(it.id) : kind === 'courses' ? setCourse(it.id) : setEdit(it))}>
            {it.title} {!it.is_published && <Badge className="ml-1 bg-muted/20 text-muted">скрыт</Badge>}
          </button>
          <button className="px-1 text-muted" disabled={i === 0} onClick={() => { const ids = items.map((x) => x.id); [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]]; move.mutate(ids) }}>↑</button>
          <button className="px-1 text-muted" disabled={i === items.length - 1} onClick={() => { const ids = items.map((x) => x.id); [ids[i + 1], ids[i]] = [ids[i], ids[i + 1]]; move.mutate(ids) }}>↓</button>
          <button className="px-1 text-xs text-accent" onClick={() => setEdit(it)}>изм.</button>
          <button className="px-1 text-loss" onClick={async () => { if (await confirmDialog('Удалить?')) del.mutate(it.id) }}><Trash2 className="h-4 w-4" /></button>
        </Card>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ system & audit
function System() {
  const q = useAdmin(['system'], '/system')
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  const d = q.data
  const ok = (v: boolean | null | undefined) => (v === null || v === undefined ? <span className="text-muted">—</span> : v ? <span className="text-profit">OK</span> : <span className="text-loss">ОШИБКА</span>)
  return (
    <div className="space-y-3">
      <Card className="space-y-1.5 text-[13px]">
        <div className="flex justify-between"><span>База данных</span>{ok(d.database?.ok)}</div>
        <div className="flex justify-between"><span>Redis</span>{ok(d.redis?.ok)}</div>
        <div className="flex justify-between"><span>Worker</span>{ok(d.worker?.alive)}</div>
        <div className="flex justify-between"><span>Сессий в работе</span><span>{d.worker?.running_sessions ?? '—'}</span></div>
        {d.binodex && <>
          <div className="flex justify-between"><span>Каталог Binodex</span>{ok(d.binodex.catalog_fresh)}</div>
          <div className="flex justify-between"><span>Пар в каталоге</span><span>{d.binodex.pairs}</span></div>
          <div className="flex justify-between"><span>REAL-адаптер</span><span>{d.binodex.real_adapter ? 'есть' : 'нет'}</span></div>
          <div className="flex justify-between"><span>Partner API</span><span>{d.binodex.partner_api ? 'есть' : 'нет'}</span></div>
          {d.binodex.last_error && <Notice kind="danger">{d.binodex.last_error}</Notice>}
        </>}
      </Card>
      {d.env && (
        <>
          <SectionTitle>ENV (только наличие значений)</SectionTitle>
          <Card className="grid grid-cols-2 gap-1 font-mono text-[11.5px]">
            {Object.entries(d.env).filter(([k]) => k !== 'problems').map(([k, v]) => (
              <div key={k} className="flex justify-between gap-2"><span className="truncate text-muted">{k}</span><span>{String(v)}</span></div>
            ))}
          </Card>
          {d.env.problems?.length > 0 && <Notice kind="danger">{d.env.problems.join('; ')}</Notice>}
        </>
      )}
    </div>
  )
}

function Audit() {
  const q = useAdmin(['audit'], '/audit')
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  return q.data.items.length === 0 ? <Empty title="Журнал пуст" /> : (
    <div className="space-y-2">
      {q.data.items.map((r: any) => (
        <Card key={r.id} className="space-y-1 py-2.5 text-[12.5px]">
          <div className="flex justify-between"><b>{r.action}</b><span className="text-muted">{dateTime(r.at)} · {r.via}</span></div>
          <div className="text-muted">{r.actor_role} {r.actor_id} → {r.target_type ?? ''} {r.target_id ?? ''}</div>
          {(r.before || r.after) && <div className="font-mono text-[11px] text-muted">{JSON.stringify(r.before)} → {JSON.stringify(r.after)}</div>}
          {r.reason && <div>Причина: {r.reason}</div>}
        </Card>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ managed trading (experienced trader)
type MUser = { user_id: number; name: string; username: string | null; linked: boolean; kill_switch: boolean; blocked: boolean
  consent: { demo: boolean; real: boolean; max_stake: string }; balances: Record<string, string | null> }

const ORDER_STATUS: Record<string, string> = { pending: 'в очереди', sent: 'отправлена', confirmed: 'открыта', failed: 'не открыта', unknown: 'проверяется' }

function ManagedTicket({ u, onBack }: { u: MUser; onBack: () => void }) {
  const qc = useQueryClient()
  const showToast = useApp((st) => st.showToast)
  const cfg = useConfig()
  const accounts = (['demo', 'real'] as const).filter((a) => u.consent[a])
  const [account, setAccount] = useState<'demo' | 'real'>(accounts[0] ?? 'demo')
  const [assetId, setAssetId] = useState<number | null>(null)
  const [asset, setAsset] = useState<Asset | null>(null)
  const [expiry, setExpiry] = useState(60)
  const [stake, setStake] = useState('1')
  const orders = useAdmin<{ items: any[] }>(['managed-orders', u.user_id], `/managed/orders?user_id=${u.user_id}`)
  const place = useMutation({
    mutationFn: (direction: 'up' | 'down') => api<any>('/admin/managed/trade', {
      body: { user_id: u.user_id, account, asset_id: assetId, direction, stake, expiry_sec: expiry } }),
    onSuccess: (r) => { showToast(`Сделка ${r.symbol} отправлена`, 'ok'); setTimeout(() => qc.invalidateQueries({ queryKey: ['admin', 'managed-orders'] }), 2500) },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const go = async (direction: 'up' | 'down') => {
    if (!asset) return
    const ok = await confirmDialog(`${u.name}: ${asset.symbol} ${direction === 'up' ? 'ВВЕРХ' : 'ВНИЗ'}, $${stake}, ${expiryCode(expiry)}, ${account === 'real' ? 'РЕАЛЬНЫЙ' : 'демо'} счёт. Открыть?`)
    if (ok) place.mutate(direction)
  }
  const over = Number(stake) > Number(u.consent.max_stake)
  return (
    <div className="space-y-3">
      <button onClick={onBack} className="flex items-center gap-1 text-[13px] font-semibold text-muted"><ChevronLeft className="h-4 w-4" /> Все трейдеры</button>
      <Card className="space-y-1">
        <div className="text-[17px] font-bold">{u.name}{u.username ? <span className="ml-1.5 text-[13px] font-normal text-muted">@{u.username}</span> : null}</div>
        <div className="text-[12.5px] text-muted">Лимит пользователя на сделку: ${u.consent.max_stake}</div>
        {u.kill_switch && <Notice kind="danger">У пользователя включён личный стоп — сделки не откроются.</Notice>}
      </Card>
      <Segmented value={account} onChange={setAccount} options={accounts.map((a) => ({
        value: a, label: `${a === 'real' ? 'Реальный' : 'Демо'} · ${u.balances[a] != null ? money(u.balances[a]!) : '—'}` }))} />
      <SectionTitle>Пара</SectionTitle>
      <AssetPicker expiry={expiry} selected={assetId} allowScanner={false} onSelect={(id, a) => { setAssetId(id); setAsset(a ?? null) }} />
      <SectionTitle>Время сделки</SectionTitle>
      <ExpiryGrid value={expiry} onChange={setExpiry} options={cfg.data?.expiries ?? [60]}
        isDisabled={(e) => (asset ? e < asset.min_expiry || e > asset.max_expiry : false)} />
      <SectionTitle>Сумма</SectionTitle>
      <Input inputMode="decimal" value={stake} onChange={(e) => setStake(e.target.value.replace(',', '.'))} />
      {over && <Notice kind="warn">Больше лимита пользователя (${u.consent.max_stake}) — сервер не откроет сделку.</Notice>}
      <div className="grid grid-cols-2 gap-2 pt-1">
        <Button variant="up" disabled={!asset || over || place.isPending || !(Number(stake) > 0)} onClick={() => go('up')}>Вверх</Button>
        <Button variant="down" disabled={!asset || over || place.isPending || !(Number(stake) > 0)} onClick={() => go('down')}>Вниз</Button>
      </div>
      <SectionTitle>Сделки трейдера на этом счёте</SectionTitle>
      {(orders.data?.items ?? []).length === 0 ? <Empty title="Пока нет" /> : (
        <Card className="divide-y divide-line py-1">
          {orders.data!.items.slice(0, 20).map((o) => (
            <div key={o.order_id} className="flex items-center justify-between py-2.5 text-[13.5px]">
              <div><div>{o.symbol} <span className={o.direction === 'up' ? 'text-profit' : 'text-loss'}>{o.direction === 'up' ? 'вверх' : 'вниз'}</span> · ${o.stake}</div>
                <div className="text-[11.5px] text-muted">{dateTime(o.created_at)} · {o.account === 'real' ? 'реальный' : 'демо'} · {ORDER_STATUS[o.status] ?? o.status}{o.error ? ` · ${o.error}` : ''}</div></div>
              <div className={`font-semibold ${pnlClass(o.pnl)}`}>{o.result && o.result !== 'pending' ? money(o.pnl, true) : '…'}</div>
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}

function Managed() {
  const q = useAdmin<{ items: MUser[] }>(['managed-users'], '/managed/users')
  const [sel, setSel] = useState<MUser | null>(null)
  if (sel) return <ManagedTicket u={sel} onBack={() => setSel(null)} />
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} />
  const items = q.data!.items
  return (
    <div className="space-y-3">
      <p className="px-0.5 text-[13px] text-muted">Пользователи, которые разрешили открывать сделки на своём счёте. Каждая сделка — в пределах их лимита, с уведомлением и записью в журнал.</p>
      {items.length === 0 ? <Empty title="Пока никто не разрешил управление" /> : (
        <Card className="divide-y divide-line py-0">
          {items.map((u) => (
            <button key={u.user_id} onClick={() => setSel(u)} disabled={!u.linked || u.blocked}
              className="flex w-full items-center justify-between py-3 text-left disabled:opacity-40">
              <div>
                <div className="text-[14.5px] font-semibold">{u.name}</div>
                <div className="text-[12px] text-muted">
                  {u.consent.demo ? 'демо' : ''}{u.consent.demo && u.consent.real ? ' + ' : ''}{u.consent.real ? 'реальный' : ''} · лимит ${u.consent.max_stake}
                  {!u.linked ? ' · Binodex не подключён' : ''}{u.kill_switch ? ' · личный стоп' : ''}
                </div>
              </div>
              <div className="text-right text-[13px] tabular-nums">
                {Object.entries(u.balances).map(([a, b]) => <div key={a}><span className="text-muted">{a === 'real' ? 'Р' : 'Д'}</span> {b != null ? money(String(b)) : '—'}</div>)}
              </div>
            </button>
          ))}
        </Card>
      )}
    </div>
  )
}

export default function AdminPage() {
  const me = useQuery({ queryKey: ['admin', 'me'], queryFn: () => api<{ role: string; permissions: string[] }>('/admin/me'), retry: false })
  const [tab, setTab] = useState<Tab>('overview')
  if (me.isLoading) return <Loading />
  if (me.isError) return <ErrorState error={me.error} />
  const perms = me.data!.permissions
  const tabs: { value: Tab; label: string; perm: string }[] = [
    { value: 'overview', label: 'Обзор', perm: 'users.read' }, { value: 'users', label: 'Юзеры', perm: 'users.read' },
    { value: 'managed', label: 'Управление', perm: 'managed.trade' },
    { value: 'trading', label: 'Торговля', perm: 'trading.read' }, { value: 'education', label: 'Курсы', perm: 'education.edit' },
    { value: 'system', label: 'Система', perm: 'system.read' }, { value: 'audit', label: 'Журнал', perm: 'audit.read' },
  ]
  const visible = tabs.filter((t) => perms.includes(t.perm))
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between"><h1 className="text-[18px] font-bold">Админ-панель</h1><Badge className="bg-accent-soft text-accent">{me.data!.role}</Badge></div>
      <div className="overflow-x-auto"><div className="min-w-[520px]"><Segmented value={tab} onChange={setTab} options={visible.map((t) => ({ value: t.value, label: t.label }))} /></div></div>
      {tab === 'overview' && <Overview />}
      {tab === 'users' && <Users perms={perms} />}
      {tab === 'managed' && <Managed />}
      {tab === 'trading' && <Trading perms={perms} />}
      {tab === 'education' && <EducationAdmin />}
      {tab === 'system' && <System />}
      {tab === 'audit' && <Audit />}
    </div>
  )
}
