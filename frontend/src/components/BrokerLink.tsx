import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Link2, Mail } from 'lucide-react'
import { useState } from 'react'
import { api, errorText } from '../lib/api'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Button, Card, Field, Input, Notice } from './ui'

export function BrokerLink({ compact = false }: { compact?: boolean }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const status = useQuery({ queryKey: ['broker-status'], queryFn: () => api<any>('/broker/status') })
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [step, setStep] = useState<'email' | 'code'>('email')
  const [err, setErr] = useState<string | null>(null)

  const send = useMutation({
    mutationFn: () => api('/broker/binodex/send-code', { body: { email } }),
    onSuccess: () => { setStep('code'); setErr(null); haptic('light') },
    onError: (e) => setErr(errorText(e)),
  })
  const link = useMutation({
    mutationFn: () => api('/broker/binodex/link', { body: { email, code } }),
    onSuccess: () => {
      haptic('success'); showToast('Binodex подключён', 'ok')
      qc.invalidateQueries({ queryKey: ['me'] }); qc.invalidateQueries({ queryKey: ['broker-status'] }); qc.invalidateQueries({ queryKey: ['balance'] })
    },
    onError: (e) => setErr(errorText(e)),
  })
  const oauth = useMutation({
    mutationFn: () => api<{ url: string }>('/broker/binodex/oauth/start'),
    onSuccess: (d) => { openExternal(d.url); showToast('После входа вернись в Telegram и обнови экран', 'info') },
    onError: (e) => setErr(errorText(e)),
  })

  if (status.data && status.data.configured === false) {
    return <Notice>Подключение брокера ещё не настроено администратором.</Notice>
  }
  return (
    <Card className="space-y-3">
      <div className="flex items-center gap-2">
        <Link2 className="h-5 w-5 text-accent" />
        <div className="font-semibold">Подключи аккаунт Binodex</div>
      </div>
      {!compact && <p className="text-[13px] text-muted">Вход по коду из письма. Пароль не нужен и нигде не хранится; токены доступа хранятся на сервере в зашифрованном виде.</p>}
      {step === 'email' ? (
        <>
          <Field label="E-mail аккаунта Binodex">
            <Input type="email" autoComplete="email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Button full onClick={() => send.mutate()} loading={send.isPending} disabled={!email.includes('@')}><Mail className="h-4 w-4" /> Получить код</Button>
        </>
      ) : (
        <>
          <Field label={`Код из письма на ${email}`}>
            <Input inputMode="numeric" autoComplete="one-time-code" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value.trim())} />
          </Field>
          <Button full onClick={() => link.mutate()} loading={link.isPending} disabled={code.length < 3}><KeyRound className="h-4 w-4" /> Подключить</Button>
          <div className="flex justify-between text-[12.5px]">
            <button className="text-muted" onClick={() => { setStep('email'); setCode('') }}>Изменить e-mail</button>
            <button className="text-accent" disabled={send.isPending} onClick={() => send.mutate()}>Отправить код ещё раз</button>
          </div>
        </>
      )}
      {status.data?.oauth_available && (
        <Button variant="secondary" full onClick={() => oauth.mutate()} loading={oauth.isPending}>Войти через Binodex</Button>
      )}
      {err && <Notice kind="danger">{err}</Notice>}
      <p className="text-[11px] text-muted">Новый e-mail будет зарегистрирован в Binodex автоматически.</p>
    </Card>
  )
}
