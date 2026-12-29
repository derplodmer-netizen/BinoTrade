import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { createHashRouter, Navigate, RouterProvider } from 'react-router-dom'
import { BrandMark } from './components/Brand'
import { Layout } from './components/Layout'
import { Button, ErrorState, Loading } from './components/ui'
import '@fontsource-variable/manrope'
import './index.css'
import { ApiError, DEV_AUTH, ensureAuth } from './lib/api'
import { initTelegram, inTelegram } from './lib/telegram'
import { ReferralsPage, StatsPage, TokensPage } from './pages/Account'
import AdminPage from './pages/admin/Admin'
import { CoursePage, EducationHome, LessonPage } from './pages/Education'
import HomePage from './pages/Home'
import LevelsPage from './pages/Levels'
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

// HashRouter: the bot opens deep links like <WEBAPP_URL>/#/tokens without any server routing.
const router = createHashRouter([
  {
    path: '/',
    element: <Layout />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'signals', element: <Navigate to="/signals/otc" replace /> },
      { path: 'signals/:market', element: <OptionsPage /> },
      { path: 'markets/:market', element: <LevelsPage /> },
      { path: 'options', element: <Navigate to="/signals/otc" replace /> },
      { path: 'education', element: <EducationHome /> },
      { path: 'education/course/:id', element: <CoursePage /> },
      { path: 'education/lesson/:id', element: <LessonPage /> },
      { path: 'futures', element: <Navigate to="/markets/futures" replace /> },
      { path: 'forex', element: <Navigate to="/markets/forex" replace /> },
      { path: 'profile', element: <ProfilePage /> },
      { path: 'tokens', element: <TokensPage /> },
      { path: 'stats', element: <StatsPage /> },
      { path: 'referrals', element: <ReferralsPage /> },
      { path: 'admin', element: <AdminPage /> },
      { path: '*', element: <Navigate to="/" replace /> },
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
  if (state === 'loading') {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center gap-2">
        <BrandMark size={52} />
        <Loading text="Входим через Telegram…" />
      </div>
    )
  }
  if (state === 'outside') {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center px-8 text-center">
        <BrandMark size={56} />
        <div className="mt-5 text-[20px] font-extrabold tracking-tight">BinoTrade открывается в Telegram</div>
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
