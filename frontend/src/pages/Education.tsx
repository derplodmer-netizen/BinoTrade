import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, ChevronLeft, ChevronRight, Circle, Lock, PlayCircle } from 'lucide-react'
import { Fragment, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Button, Card, Empty, ErrorState, Loading, SectionTitle } from '../components/ui'
import { api, errorText } from '../lib/api'
import { haptic } from '../lib/telegram'
import { useApp } from '../store/app'

// Minimal, safe markdown: **bold**, headings (#), lists (- / 1.), paragraphs. No HTML is ever injected.
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**') ? <strong key={i}>{part.slice(2, -2)}</strong> : <Fragment key={i}>{part}</Fragment>)
}

export function Markdown({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/)
  return (
    <div className="prose-lesson">
      {blocks.map((b, i) => {
        const lines = b.split('\n')
        if (lines.every((l) => /^(\s*[-*]|\s*\d+\.)\s+/.test(l))) {
          return <ul key={i}>{lines.map((l, j) => <li key={j}>{inline(l.replace(/^(\s*[-*]|\s*\d+\.)\s+/, ''))}</li>)}</ul>
        }
        const h = /^(#{1,3})\s+(.*)$/.exec(b)
        if (h) return <h3 key={i}>{inline(h[2])}</h3>
        return <p key={i}>{lines.map((l, j) => <Fragment key={j}>{inline(l)}{j < lines.length - 1 && <br />}</Fragment>)}</p>
      })}
    </div>
  )
}

export function EducationHome() {
  const q = useQuery({ queryKey: ['education'], queryFn: () => api<{ categories: any[] }>('/education') })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  if (!q.data!.categories.length) return <Empty title="Курсы скоро появятся" text="Администратор ещё не опубликовал материалы." />
  return (
    <div>
      <div className="pt-2">
        <h1 className="text-[26px] font-bold leading-tight tracking-[-0.02em]">Обучение</h1>
        <p className="mt-1 text-[14px] text-muted">Короткие уроки о том, как читать рынок и сигналы.</p>
      </div>
      {q.data!.categories.map((cat) => (
        <div key={cat.id}>
          <SectionTitle>{cat.title}</SectionTitle>
          <div className="space-y-2">
            {cat.courses.map((c: any) => (
              <Link key={c.id} to={`/education/course/${c.id}`}>
                <Card className="flex items-center gap-3 transition-colors hover:border-accent/40">
                  {c.cover_url ? <img src={c.cover_url} alt="" className="h-14 w-14 rounded-lg object-cover" /> :
                    <div className="flex h-14 w-14 items-center justify-center rounded-lg bg-accent-soft"><PlayCircle className="h-6 w-6 text-accent" /></div>}
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[15px] font-semibold">{c.title}</div>
                    <div className="mt-0.5 line-clamp-2 text-[12.5px] text-muted">{c.description}</div>
                    <div className="mt-1.5 h-1 overflow-hidden rounded bg-line">
                      <div className="h-full bg-accent" style={{ width: `${c.lessons ? (c.completed / c.lessons) * 100 : 0}%` }} />
                    </div>
                  </div>
                  <div className="text-right text-[11px] text-muted">
                    {!c.unlocked && <Lock className="ml-auto mb-1 h-4 w-4 text-accent" />}
                    <span className="tabular-nums">{c.completed ?? 0} из {c.lessons ?? 0}</span>
                  </div>
                </Card>
              </Link>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

export function CoursePage() {
  const { id } = useParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const q = useQuery({ queryKey: ['course', id], queryFn: () => api<any>(`/education/courses/${id}`) })
  const unlock = useMutation({
    mutationFn: () => api(`/education/courses/${id}/unlock`, { method: 'POST' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['course', id] }); qc.invalidateQueries({ queryKey: ['me'] }) },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const c = q.data
  return (
    <div className="space-y-3">
      <button onClick={() => nav('/education')} className="flex items-center gap-1 text-[13px] text-muted"><ChevronLeft className="h-4 w-4" /> Курсы</button>
      <div><h1 className="text-[20px] font-bold">{c.title}</h1><p className="mt-1 text-[13.5px] text-muted">{c.description}</p></div>
      {!c.unlocked ? (
        <Button full onClick={() => unlock.mutate()} loading={unlock.isPending}><Lock className="h-4 w-4" /> Открыть за {c.token_cost} ток.</Button>
      ) : c.resume_lesson_id ? (
        <Button full onClick={() => nav(`/education/lesson/${c.resume_lesson_id}`)}>Продолжить обучение</Button>
      ) : null}
      <div className="space-y-1.5">
        {c.lessons.map((l: any, i: number) => (
          <button key={l.id} disabled={!c.unlocked} onClick={() => nav(`/education/lesson/${l.id}`)}
            className="flex w-full items-center gap-3 rounded-xl border border-line bg-card px-3 py-3 text-left disabled:opacity-50">
            {l.completed ? <CheckCircle2 className="h-5 w-5 text-profit" /> : <Circle className="h-5 w-5 text-muted" />}
            <span className="flex-1 text-[14px]">{i + 1}. {l.title}</span>
            {l.has_video && <PlayCircle className="h-4 w-4 text-muted" />}
          </button>
        ))}
      </div>
    </div>
  )
}

export function LessonPage() {
  const { id } = useParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['lesson', id], queryFn: () => api<any>(`/education/lessons/${id}`) })
  const done = useMutation({
    mutationFn: () => api(`/education/lessons/${id}/complete`, { method: 'POST' }),
    onSuccess: () => { haptic('success'); qc.invalidateQueries({ queryKey: ['lesson', id] }); qc.invalidateQueries({ queryKey: ['education'] }) },
  })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const l = q.data
  return (
    <div className="space-y-4">
      <button onClick={() => nav(`/education/course/${l.course_id}`)} className="flex items-center gap-1 text-[13px] text-muted"><ChevronLeft className="h-4 w-4" /> К курсу</button>
      <h1 className="text-[20px] font-bold">{l.title}</h1>
      {l.youtube_id && (
        <div className="aspect-video overflow-hidden rounded-xl2 border border-line">
          <iframe className="h-full w-full" src={`https://www.youtube-nocookie.com/embed/${l.youtube_id}`} title={l.title}
            allow="accelerometer; encrypted-media; gyroscope; picture-in-picture" allowFullScreen referrerPolicy="strict-origin-when-cross-origin" />
        </div>
      )}
      {!l.youtube_id && l.video_url && <video className="w-full rounded-xl2" src={l.video_url} controls playsInline />}
      <Markdown text={l.body} />
      {l.images?.map((src: string) => <img key={src} src={src} alt="" className="w-full rounded-xl2 border border-line" loading="lazy" />)}
      <Button full variant={l.completed ? 'secondary' : 'primary'} onClick={() => done.mutate()} loading={done.isPending} disabled={l.completed}>
        {l.completed ? 'Урок пройден' : 'Отметить как пройденный'}
      </Button>
      <div className="flex justify-between">
        <Button variant="ghost" disabled={!l.prev_id} onClick={() => nav(`/education/lesson/${l.prev_id}`)}><ChevronLeft className="h-4 w-4" /> Назад</Button>
        <Button variant="ghost" disabled={!l.next_id} onClick={() => nav(`/education/lesson/${l.next_id}`)}>Далее <ChevronRight className="h-4 w-4" /></Button>
      </div>
    </div>
  )
}
