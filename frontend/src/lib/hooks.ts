import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api } from './api'

export type Me = {
  access: { granted: boolean; reason: 'ok' | 'not_linked' | 'not_partner'; message: string; ref_link: string | null; required: boolean }
  id: number
  username: string | null
  first_name: string | null
  photo_url: string | null
  registered_at: string
  role: 'OWNER' | 'ADMIN' | 'SUPPORT' | 'USER'
  kill_switch: boolean
  tokens: number
  ref_code: string
  broker: { linked: boolean; status: string | null; method: string | null }
  settings: { notifications: boolean; signal_alerts: boolean; language: string }
  app: { name: string; mode: 'mock' | 'binodex' | 'none'; accounts: string[]; support: string; features: Record<string, any> }
}

export type MarketConfig = {
  expiries: number[]
  default_expiry: number
  min_payout: number
  decision_window: number
  min_stake: string
  max_stake: string
  max_trades_per_session: number
  max_session_duration: number
  max_session_loss: string
  max_daily_loss: string
  accounts: string[]
  mode: string
  signal_mode: boolean
  auto_trading: boolean
  real_trading: boolean
  kill_switch: boolean
}

export const useMe = () => useQuery({ queryKey: ['me'], queryFn: () => api<Me>('/users/me'), staleTime: 15_000 })
export const useConfig = () => useQuery({ queryKey: ['config'], queryFn: () => api<MarketConfig>('/market/config'), staleTime: 30_000 })

export function useOnline(): boolean {
  const [online, setOnline] = useState(navigator.onLine)
  useEffect(() => {
    const on = () => setOnline(true)
    const off = () => setOnline(false)
    window.addEventListener('online', on)
    window.addEventListener('offline', off)
    return () => {
      window.removeEventListener('online', on)
      window.removeEventListener('offline', off)
    }
  }, [])
  return online
}

export function useNow(intervalMs = 250): number {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(t)
  }, [intervalMs])
  return now
}
