// Thin typed wrapper over the official Telegram Mini Apps SDK (telegram-web-app.js).
// The app never trusts anything here for authorisation: initData is sent to the server once and validated there.

type HapticStyle = 'light' | 'medium' | 'heavy'
interface TgWebApp {
  initData: string
  initDataUnsafe: { user?: { id: number; first_name?: string; username?: string }; start_param?: string }
  platform: string
  version: string
  colorScheme: 'light' | 'dark'
  ready(): void
  expand(): void
  close(): void
  setHeaderColor?(c: string): void
  setBackgroundColor?(c: string): void
  disableVerticalSwipes?(): void
  openLink(url: string, opts?: { try_instant_view?: boolean }): void
  openTelegramLink(url: string): void
  showConfirm?(msg: string, cb: (ok: boolean) => void): void
  HapticFeedback?: { impactOccurred(s: HapticStyle): void; notificationOccurred(t: 'error' | 'success' | 'warning'): void }
  BackButton?: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void }
  isVersionAtLeast?(v: string): boolean
}

declare global {
  interface Window { Telegram?: { WebApp?: TgWebApp } }
}

export const tg: TgWebApp | undefined = typeof window !== 'undefined' ? window.Telegram?.WebApp : undefined

export function initTelegram(): void {
  if (!tg) return
  try {
    tg.ready()
    tg.expand()
    tg.setHeaderColor?.('#0B0C0E')
    tg.setBackgroundColor?.('#0B0C0E')
    if (tg.isVersionAtLeast?.('7.7')) tg.disableVerticalSwipes?.()
  } catch {
    /* older clients */
  }
}

export const initData = (): string => tg?.initData ?? ''
export const inTelegram = (): boolean => Boolean(tg?.initData)

export function haptic(kind: HapticStyle | 'success' | 'error' | 'warning' = 'light'): void {
  try {
    if (kind === 'success' || kind === 'error' || kind === 'warning') tg?.HapticFeedback?.notificationOccurred(kind)
    else tg?.HapticFeedback?.impactOccurred(kind)
  } catch {
    /* ignore */
  }
}

export function openExternal(url: string): void {
  if (tg) tg.openLink(url)
  else window.open(url, '_blank', 'noopener,noreferrer')
}

export function openTelegram(url: string): void {
  if (tg) tg.openTelegramLink(url)
  else window.open(url, '_blank', 'noopener,noreferrer')
}

export function confirmDialog(message: string): Promise<boolean> {
  return new Promise((resolve) => {
    if (tg?.showConfirm) tg.showConfirm(message, (ok) => resolve(ok))
    else resolve(window.confirm(message))
  })
}
