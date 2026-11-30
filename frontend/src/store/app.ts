// UI state only (no secrets, nothing persisted to browser storage).
import { create } from 'zustand'

type AppState = {
  account: string | null           // selected trading account: demo | real | mock
  setAccount: (a: string) => void
  toast: { text: string; kind: 'ok' | 'error' | 'info' } | null
  showToast: (text: string, kind?: 'ok' | 'error' | 'info') => void
  clearToast: () => void
  prompt: { label: string; resolve: (v: string | null) => void } | null
  ask: (label: string) => Promise<string | null>
}

let timer: ReturnType<typeof setTimeout> | undefined

export const useApp = create<AppState>((set) => ({
  account: null,
  setAccount: (account) => set({ account }),
  toast: null,
  showToast: (text, kind = 'info') => {
    clearTimeout(timer)
    set({ toast: { text, kind } })
    timer = setTimeout(() => set({ toast: null }), 3500)
  },
  clearToast: () => set({ toast: null }),
  // In-app text prompt: window.prompt is not reliable inside Telegram mobile WebViews.
  prompt: null,
  ask: (label) => new Promise((resolve) => set({ prompt: { label, resolve: (v) => { set({ prompt: null }); resolve(v) } } })),
}))
