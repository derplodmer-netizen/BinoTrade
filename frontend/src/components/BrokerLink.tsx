import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, KeyRound, Mail, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { api, ApiError, errorText } from '../lib/api'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Button, Card, Field, Input, Notice } from './ui'

export function BrokerLink({ compact = false, flat = false }: { compact?: boolean; flat?: boolean }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const status = useQuery({ queryKey: ['broker-status'], queryFn: () => api<any>('/broker/status') })
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [step, setStep] = useState<'email' | 'code'>('email')
  const [err, setErr] = useState<{ text: string; server: boolean } | null>(null)
  const fail = (e: unknown) => setErr({ text: errorText(e), server: e instanceof ApiError && e.status >= 500 })

  const send = useMutation({
    mutationFn: () => api('/broker/binodex/send-code', { body: { email } }),
    onSuccess: () => { setStep('code'); setErr(null); haptic('light') },
    onError: fail,
  })
  const link = useMutation({
    mutationFn: () => api('/broker/binodex/link', { body: { email, code } }),
    onSuccess: () => {
      haptic('success'); showToast('Binodex подключён', 'ok')
      qc.invalidateQueries({ queryKey: ['me'] }); qc.invalidateQueries({ queryKey: ['broker-status'] }); qc.invalidateQueries({ queryKey: ['balance'] })
    },
    onError: fail,
  })
  const oauth = useMutation({
    mutationFn: () => api<{ url: string }>('/broker/binodex/oauth/start'),
    onSuccess: (d) => { openExternal(d.url); showToast('После входа вернись в Telegram и обнови экран', 'info') },
    onError: fail,
  })

  if (status.data && status.data.configured === false) {
    return <Notice>Подключение брокера ещё не настроено.</Notice>
  }
  return (
    <Card tone={flat ? 'flat' : 'card'} className="space-y-4">
      {!compact && (
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-accent"><ShieldCheck className="h-5 w-5" /></div>
          <div>
            <div className="text-[15px] font-bold">Подключение Binodex</div>
            <p className="mt-0.5 text-[13px] text-muted">Вход по коду из письма. Пароль не нужен, ключи доступа хранятся на сервере в зашифрованном виде.</p>
          </div>
        </div>
      )}
      {step === 'email' ? (
        <>
          <Field label="E-mail аккаунта Binodex">
            <Input type="email" inputMode="email" autoComplete="email" placeholder="you@example.com" value={email}
              onChange={(e) => { setEmail(e.target.value); setErr(null) }} />
          </Field>
          <Button full onClick={() => send.mutate()} loading={send.isPending} disabled={!/^\S+@\S+\.\S+$/.test(email)}>
            <Mail className="h-4 w-4" /> Получить код
          </Button>
        </>
      ) : (
        <>
          <button className="flex items-center gap-1.5 text-[13px] font-semibold text-muted" onClick={() => { setStep('email'); setCode(''); setErr(null) }}>
            <ArrowLeft className="h-4 w-4" /> {email}
          </button>
          <Field label="Код из письма">
            <Input inputMode="numeric" autoComplete="one-time-code" placeholder="••••••" value={code}
              className="text-center text-[22px] tracking-[0.4em]" onChange={(e) => { setCode(e.target.value.trim()); setErr(null) }} />
          </Field>
          <Button full onClick={() => link.mutate()} loading={link.isPending} disabled={code.length < 3}><KeyRound className="h-4 w-4" /> Подключить</Button>
          <button className="w-full text-center text-[13px] font-semibold text-accent disabled:opacity-40" disabled={send.isPending} onClick={() => send.mutate()}>
            Отправить код ещё раз
          </button>
        </>
      )}
      {status.data?.oauth_available && step === 'email' && (
        <Button variant="secondary" full onClick={() => oauth.mutate()} loading={oauth.isPending}>Войти через сайт Binodex</Button>
      )}
      {err && <Notice kind={err.server ? 'warn' : 'danger'}>{err.text}</Notice>}
    </Card>
  )
}
