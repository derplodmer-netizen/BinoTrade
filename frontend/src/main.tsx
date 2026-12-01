import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { createHashRouter, Navigate, RouterProvider } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Button, ErrorState, Loading } from './components/ui'
import './index.css'
import { ApiError, DEV_AUTH, ensureAuth } from './lib/api'
import { initTelegram, inTelegram } from './lib/telegram'
import { ReferralsPage, StatsPage, TokensPage } from './pages/Account'
import AdminPage from './pages/admin/Admin'
import { ComingSoon } from './pages/ComingSoon'
import { CoursePage, EducationHome, LessonPage } from './pages/Education'
import OptionsPage from './pages/Options'
import ProfilePage from './pages/Profile'

initTelegram()

const queryClient: QueryClient = new QueryClient({
  // The server answers registration_required when access is not granted: refresh the profile to show onboarding.
  queryCache: new QueryCache({
    onError: (err) => {
      if (err instanceof ApiError && err.code === 'registration_required') queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  }),
  defaultOptions: {
    queries: {
      retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
      refetchOnWindowFocus: true,
      staleTime: 5_000,
    },
  },
})

// HashRouter: the bot opens deep links like <WEBAPP_URL>/#/education without any server routing.
const router = createHashRouter([
  {
    path: '/',
    element: <Layout />,
    children: [
      { index: true, element: <Navigate to="/options" replace /> },
      { path: 'options', element: <OptionsPage /> },
      { path: 'futures', element: <ComingSoon market="futures" /> },
      { path: 'forex', element: <ComingSoon market="forex" /> },
      { path: 'education', element: <EducationHome /> },
      { path: 'education/course/:id', element: <CoursePage /> },
      { path: 'education/lesson/:id', element: <LessonPage /> },
      { path: 'profile', element: <ProfilePage /> },
      { path: 'tokens', element: <TokensPage /> },
      { path: 'stats', element: <StatsPage /> },
      { path: 'referrals', element: <ReferralsPage /> },
      { path: 'admin', element: <AdminPage /> },
      { path: '*', element: <Navigate to="/options" replace /> },
    ],
  },
])

function Boot() {
  const [state, setState] = useState<'loading' | 'ready' | 'outside' | Error>('loading')
  const run = () => {
    setState('loading')
    ensureAuth().then(() => setState('ready')).catch((e) => setState(e))
  }
  useEffect(() => {
    if (!inTelegram() && !DEV_AUTH) setState('outside')
    else run()
  }, [])
  if (state === 'loading') return <div className="flex min-h-[100dvh] items-center justify-center"><Loading text="Вход через Telegram…" /></div>
  if (state === 'outside') {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center px-8 text-center">
        <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-accent text-2xl font-black text-black">B</div>
        <div className="text-[18px] font-bold">BinoTrade работает внутри Telegram</div>
        <p className="mt-2 text-[14px] text-muted">Открой бота BinoTrade и нажми «Открыть BinoTrade».</p>
      </div>
    )
  }
  if (state instanceof Error) {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center">
        <ErrorState error={state} />
        <Button variant="secondary" onClick={run}>Повторить вход</Button>
      </div>
    )
  }
  return <RouterProvider router={router} />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <Boot />
    </QueryClientProvider>
  </StrictMode>,
)
