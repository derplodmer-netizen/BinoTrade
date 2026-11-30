import { useQuery } from '@tanstack/react-query'
import { Circle } from 'lucide-react'
import { useEffect } from 'react'
import { api } from '../lib/api'
import { money } from '../lib/format'
import type { Me } from '../lib/hooks'
import { useApp } from '../store/app'
import { Card, Segmented } from './ui'

type Balance = { demo?: { available: string }; real?: { available: string }; mock?: { available: string } }

export function AccountBar({ me }: { me: Me }) {
  const account = useApp((s) => s.account)
  const setAccount = useApp((s) => s.setAccount)
  const accounts = me.app.accounts
  useEffect(() => {
    if (!account || !accounts.includes(account)) setAccount(accounts.includes('demo') ? 'demo' : accounts[0] ?? 'demo')
  }, [account, accounts, setAccount])
  const linked = me.app.mode === 'mock' || me.broker.linked
  const bal = useQuery({
    queryKey: ['balance'],
    queryFn: () => api<Balance>('/broker/balance'),
    enabled: linked && accounts.length > 0,
    refetchInterval: 20_000,
    retry: 1,
  })
  const current = account ? (bal.data as any)?.[account]?.available : undefined
  const status = me.app.mode === 'none' ? { text: 'Брокер не настроен', cls: 'text-muted' }
    : !linked ? { text: 'Аккаунт не подключён', cls: 'text-accent' }
    : me.broker.status === 'relink_required' ? { text: 'Нужно переподключить', cls: 'text-loss' }
    : bal.isError ? { text: 'Нет связи с брокером', cls: 'text-loss' }
    : { text: me.app.mode === 'mock' ? 'MOCK: тестовые данные' : 'Binodex подключён', cls: 'text-profit' }
  return (
    <Card className="space-y-3">
      <div className="flex items-start justify-between">
        <div>
          <div className="text-[12px] text-muted">Баланс {account ? account.toUpperCase() : ''}</div>
          <div className="mt-0.5 font-mono text-[26px] font-semibold tracking-tight">
            {bal.isLoading ? '…' : current !== undefined ? money(current) : '—'}
          </div>
        </div>
        <div className={`flex items-center gap-1.5 text-[12px] ${status.cls}`}>
          <Circle className="h-2 w-2 fill-current" /> {status.text}
        </div>
      </div>
      {accounts.length > 1 && (
        <Segmented
          value={account ?? accounts[0]}
          onChange={(v) => setAccount(v)}
          options={accounts.map((a) => ({ value: a, label: a === 'real' ? 'REAL' : a.toUpperCase() }))}
        />
      )}
      {account === 'real' && (
        <div className="rounded-lg bg-loss/10 px-3 py-2 text-[12px] text-loss">
          Реальный счёт: сделки открываются реальными деньгами.
        </div>
      )}
    </Card>
  )
}
