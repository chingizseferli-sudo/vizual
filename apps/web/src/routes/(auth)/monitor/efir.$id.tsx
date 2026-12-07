import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'
import { ArrowLeft, Tv } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { friendlyError } from '@/lib/friendly-error'
import { dateLocale, t } from '@/lib/i18n'

type BroadcastSegment = {
  id: string
  channel: string
  started_at: string
  duration_seconds: number
  transcript: string
  keywords: string[]
}

async function fetchSegment(id: string): Promise<BroadcastSegment | null> {
  const { data, error } = await supabase.rpc('my_broadcast_segment', { p_id: id })
  if (error) throw error
  return (data as BroadcastSegment | null) ?? null
}

function escapeRegExp(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

// Marks the matched keywords (with any suffix: "Azərişığın") in the transcript.
function Highlighted({ text, keywords }: { text: string; keywords: string[] }) {
  const parts = useMemo(() => {
    const words = keywords.filter(Boolean).map(escapeRegExp)
    if (!words.length) return [text]
    return text.split(new RegExp(`((?:${words.join('|')})[\\p{L}\\p{M}]*)`, 'giu'))
  }, [text, keywords])
  return (
    <>
      {parts.map((part, index) =>
        index % 2 === 1 ? (
          <mark key={index} className='rounded bg-warning/30 px-0.5 text-foreground'>
            {part}
          </mark>
        ) : (
          part
        )
      )}
    </>
  )
}

function BroadcastSegmentPage() {
  const { id } = Route.useParams()
  const { data, isLoading, error } = useQuery({
    queryKey: ['monitor', 'broadcast-segment', id],
    queryFn: () => fetchSegment(id),
  })

  const started = data ? new Date(data.started_at) : null
  const ended = data ? new Date(new Date(data.started_at).getTime() + data.duration_seconds * 1000) : null
  const time = (value: Date) =>
    value.toLocaleTimeString(dateLocale(), { timeZone: 'Asia/Baku', hour: '2-digit', minute: '2-digit' })

  return (
    <div className='mx-auto grid max-w-3xl gap-4 p-4 md:p-6'>
      <Link
        to='/monitor/results'
        className='inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground'
      >
        <ArrowLeft className='h-4 w-4' />
        {t("Nəticələr")}
      </Link>
      {isLoading ? <p className='text-sm text-muted-foreground'>{t("Yüklənir...")}</p> : null}
      {error ? (
        <p className='text-sm text-destructive' role='alert'>
          {friendlyError(error)}
        </p>
      ) : null}
      {!isLoading && !error && !data ? (
        <p className='text-sm text-muted-foreground'>{t("Bu efir mətni tapılmadı və ya artıq silinib.")}</p>
      ) : null}
      {data && started && ended ? (
        <article className='rounded-lg border bg-card p-4 md:p-6'>
          <div className='flex items-center gap-2 text-sm text-muted-foreground'>
            <Tv className='h-4 w-4' />
            {t("TV efiri")}
          </div>
          <h1 className='mt-1 text-xl font-semibold'>
            {data.channel},{' '}
            {started.toLocaleDateString(dateLocale(), { timeZone: 'Asia/Baku', day: '2-digit', month: '2-digit', year: 'numeric' })}{' '}
            {time(started)}–{time(ended)}
          </h1>
          {data.keywords.length ? (
            <div className='mt-2 flex flex-wrap gap-1.5'>
              {data.keywords.map((keyword) => (
                <span key={keyword} className='rounded-full bg-primary/10 px-2 py-0.5 text-xs font-bold text-primary'>
                  {keyword}
                </span>
              ))}
            </div>
          ) : null}
          <p className='mt-4 leading-7 whitespace-pre-line'>
            <Highlighted text={data.transcript} keywords={data.keywords} />
          </p>
          <p className='mt-4 text-xs text-muted-foreground'>
            {t("Mətn efirin səsindən avtomatik çıxarılıb; adlarda kiçik səhvlər ola bilər.")}
          </p>
        </article>
      ) : null}
    </div>
  )
}

export const Route = createFileRoute('/(auth)/monitor/efir/$id')({
  component: BroadcastSegmentPage,
})
