import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { Pause, Play, Plus, Trash2, Tv } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { friendlyError } from '@/lib/friendly-error'
import { isMissingTableError } from '@/lib/social-intervals'
import {
  hoursPerDay,
  monthlyCostUsd,
  normalizeActiveHours,
} from '@/features/broadcast/model'

const tvQueryKey = ['admin', 'tv'] as const

type BroadcastSettings = {
  enabled: boolean
  monthly_budget_usd: number
  usd_per_hour: number
  segment_seconds: number
}

type Channel = {
  id: string
  name: string
  stream_url: string
  referer: string | null
  active_hours: string
  active: boolean
  last_segment_at: string | null
  last_error: string | null
  last_error_at: string | null
}

type Segment = {
  id: string
  channel_id: string
  started_at: string
  duration_seconds: number
  transcript: string
  item_id: string | null
}

type Heartbeat = {
  at?: string
  enabled?: boolean
  soniox_key?: boolean
  recording?: string[]
  queued?: number
}

type Usage = { usd?: number; seconds?: number }

type TvData = {
  missing: boolean
  settings: BroadcastSettings | null
  channels: Channel[]
  segments: Segment[]
  heartbeat: Heartbeat | null
  usage: Usage | null
}

function usageKey() {
  const month = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Baku' }).slice(0, 7)
  return `broadcast_usage_${month}`
}

async function fetchTv(): Promise<TvData> {
  const [settings, channels, segments, heartbeat, usage] = await Promise.all([
    supabase.from('broadcast_settings').select('*').eq('id', 1).maybeSingle(),
    supabase.from('broadcast_channels').select('*').order('name'),
    supabase
      .from('broadcast_segments')
      .select('id,channel_id,started_at,duration_seconds,transcript,item_id')
      .order('started_at', { ascending: false })
      .limit(30),
    supabase.from('bot_runtime_state').select('value').eq('key', 'broadcast_heartbeat').maybeSingle(),
    supabase.from('bot_runtime_state').select('value').eq('key', usageKey()).maybeSingle(),
  ])
  if ([settings, channels, segments].some((r) => r.error && isMissingTableError(r.error))) {
    return { missing: true, settings: null, channels: [], segments: [], heartbeat: null, usage: null }
  }
  const failed = [settings, channels, segments].find((r) => r.error)
  if (failed?.error) throw failed.error
  return {
    missing: false,
    settings: settings.data as BroadcastSettings | null,
    channels: (channels.data || []) as Channel[],
    segments: (segments.data || []) as Segment[],
    heartbeat: (heartbeat.data?.value as Heartbeat | undefined) ?? null,
    usage: (usage.data?.value as Usage | undefined) ?? null,
  }
}

function formatDate(value: string | null | undefined) {
  if (!value) return 'hələ yox'
  return new Date(value).toLocaleString('az-AZ', {
    timeZone: 'Asia/Baku',
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function usd(value: number) {
  return `$${value.toFixed(2)}`
}

function TvAdminPage() {
  const queryClient = useQueryClient()
  const { data, isLoading, error, dataUpdatedAt } = useQuery({
    queryKey: tvQueryKey,
    queryFn: fetchTv,
    refetchInterval: 60 * 1000,
  })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: tvQueryKey })

  const settingsMutation = useMutation({
    mutationFn: async (patch: Partial<BroadcastSettings>) => {
      const { error: updateError } = await supabase
        .from('broadcast_settings')
        .update(patch)
        .eq('id', 1)
      if (updateError) throw updateError
    },
    onSettled: invalidate,
  })
  const addMutation = useMutation({
    mutationFn: async (row: Partial<Channel>) => {
      const { error: insertError } = await supabase.from('broadcast_channels').insert(row)
      if (insertError) throw insertError
    },
    onSuccess: () => {
      setName('')
      setStreamUrl('')
      setReferer('')
    },
    onSettled: invalidate,
  })
  const updateMutation = useMutation({
    mutationFn: async ({ id, patch }: { id: string; patch: Partial<Channel> }) => {
      const { error: updateError } = await supabase
        .from('broadcast_channels')
        .update(patch)
        .eq('id', id)
      if (updateError) throw updateError
    },
    onSettled: invalidate,
  })
  const deleteMutation = useMutation({
    mutationFn: async (id: string) => {
      const { error: deleteError } = await supabase.from('broadcast_channels').delete().eq('id', id)
      if (deleteError) throw deleteError
    },
    onSettled: invalidate,
  })

  const [name, setName] = useState('')
  const [streamUrl, setStreamUrl] = useState('')
  const [referer, setReferer] = useState('')
  const [hours, setHours] = useState('09:00-10:00, 14:00-15:00, 19:00-22:00')
  const [formError, setFormError] = useState('')
  const [openSegment, setOpenSegment] = useState<string | null>(null)

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const normalized = normalizeActiveHours(hours)
    if (normalized === null) {
      setFormError('Saatlar «09:00-10:00, 19:00-22:00» kimi yazılmalıdır (boş = gün boyu).')
      return
    }
    if (!/^https?:\/\//.test(streamUrl.trim())) {
      setFormError('Axın linki http(s):// ilə başlamalıdır (adətən .m3u8).')
      return
    }
    setFormError('')
    addMutation.mutate({
      name: name.trim(),
      stream_url: streamUrl.trim(),
      referer: referer.trim() || null,
      active_hours: normalized,
    })
  }

  function editHours(channel: Channel) {
    const next = window.prompt('Aktiv saatlar (Bakı vaxtı), məs. 09:00-10:00, 19:00-22:00. Boş = gün boyu.', channel.active_hours)
    if (next === null) return
    const normalized = normalizeActiveHours(next)
    if (normalized === null) {
      setFormError('Saatlar «09:00-10:00, 19:00-22:00» kimi yazılmalıdır.')
      return
    }
    updateMutation.mutate({ id: channel.id, patch: { active_hours: normalized } })
  }

  const settings = data?.settings
  const channels = data?.channels ?? []
  const activeChannels = channels.filter((channel) => channel.active)
  const usdPerHour = Number(settings?.usd_per_hour ?? 0.1)
  const estimate = monthlyCostUsd(
    activeChannels.map((channel) => channel.active_hours),
    usdPerHour
  )
  const spent = Number(data?.usage?.usd ?? 0)
  const budget = Number(settings?.monthly_budget_usd ?? 0)
  const heartbeat = data?.heartbeat
  const heartbeatFresh =
    heartbeat?.at && dataUpdatedAt - new Date(heartbeat.at).getTime() < 5 * 60 * 1000
  const channelNames = new Map(channels.map((channel) => [channel.id, channel.name]))
  const mutationError =
    settingsMutation.error || addMutation.error || updateMutation.error || deleteMutation.error

  return (
    <div className='mx-auto grid max-w-6xl gap-4 p-4 md:p-6'>
      <div>
        <div className='flex items-center gap-2'>
          <Tv className='h-6 w-6 text-muted-foreground' />
          <h1 className='text-2xl font-semibold'>TV monitorinqi</h1>
        </div>
        <p className='mt-1 text-sm text-muted-foreground'>
          Kanalın canlı yayımının yalnız səsi aktiv saatlarda yazılır, 3 dəqiqəlik hissələr
          Soniox ilə mətnə çevrilir və bütün müştərilərin açar sözləri ilə yoxlanır. Uyğun hissə
          nəticələrdə «TV efiri» kimi görünür: müştəri cümləni, kanalı və vaxtı görür, səs yazısı
          saxlanmır.
        </p>
      </div>

      {data?.missing ? (
        <div className='rounded-lg border border-destructive/25 bg-destructive/10 p-3 text-sm text-destructive'>
          TV cədvəlləri bazada hələ yoxdur. «npx supabase db push --remote» edin, sonra səhifəni yeniləyin.
        </div>
      ) : null}
      {error || mutationError ? (
        <p className='text-sm text-destructive' role='alert'>
          {friendlyError(error || mutationError)}
        </p>
      ) : null}
      {isLoading ? <p className='text-sm text-muted-foreground'>Yüklənir…</p> : null}

      {settings ? (
        <section className='grid gap-4 rounded-lg border bg-card p-4 md:grid-cols-3 md:p-5'>
          <div className='grid gap-2'>
            <div className='text-sm font-medium'>Vəziyyət</div>
            <button
              type='button'
              onClick={() => settingsMutation.mutate({ enabled: !settings.enabled })}
              disabled={settingsMutation.isPending}
              className={`inline-flex h-10 items-center justify-center gap-2 rounded-lg px-4 text-sm font-medium disabled:opacity-60 ${
                settings.enabled
                  ? 'border bg-card hover:bg-muted'
                  : 'bg-primary text-primary-foreground'
              }`}
            >
              {settings.enabled ? <Pause className='h-4 w-4' /> : <Play className='h-4 w-4' />}
              {settings.enabled ? 'Söndür' : 'Yandır'}
            </button>
            <p className='text-xs text-muted-foreground'>
              {settings.enabled ? 'Yanılıdır.' : 'Söndürülüb.'}{' '}
              {heartbeatFresh
                ? `Servis işləyir (${formatDate(heartbeat?.at)}). ${
                    heartbeat?.soniox_key ? '' : 'SONIOX_API_KEY yoxdur! '
                  }İndi yazılır: ${heartbeat?.recording?.length ? heartbeat.recording.join(', ') : 'heç biri'}.`
                : 'vizual-broadcast servisindən siqnal yoxdur.'}
            </p>
          </div>
          <BudgetForm
            budget={budget}
            usdPerHour={usdPerHour}
            disabled={settingsMutation.isPending}
            onSave={(patch) => settingsMutation.mutate(patch)}
          />
          <div className='grid content-start gap-1 text-sm'>
            <div className='font-medium'>Bu ay</div>
            <div>
              Xərc: <b>{usd(spent)}</b> / {usd(budget)} ·{' '}
              {Math.round(Number(data?.usage?.seconds ?? 0) / 3600)} saat efir
            </div>
            <div className='text-muted-foreground'>
              Aktiv kanallarla aylıq təxmin: <b>{usd(estimate)}</b>
              {estimate > budget ? ' (büdcədən çox: büdcə bitəndə yazı dayanır)' : ''}
            </div>
          </div>
        </section>
      ) : null}

      <section className='rounded-lg border bg-card p-4 md:p-5'>
        <h2 className='text-lg font-semibold'>Kanallar</h2>
        <p className='mt-1 text-xs text-muted-foreground'>
          Axın linki kanalın canlı yayım səhifəsindəki .m3u8 ünvanıdır. Servis Azərbaycandan
          kənarda işləyir: yalnız xaricdən açılan (geo-blok olmayan) axınlar işləyir. Bəzi axınlar
          Referer istəyir (pleyer səhifəsinin ünvanı).
        </p>

        <form onSubmit={submit} className='mt-4 grid gap-2 md:grid-cols-[10rem_1fr_12rem_14rem_auto]'>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder='Kanal adı'
            aria-label='Kanal adı'
            maxLength={80}
            required
            className='h-10 min-w-0 rounded-lg border bg-background px-3 text-sm'
          />
          <input
            value={streamUrl}
            onChange={(event) => setStreamUrl(event.target.value)}
            placeholder='https://…/index.m3u8'
            aria-label='Axın linki'
            required
            className='h-10 min-w-0 rounded-lg border bg-background px-3 text-sm'
          />
          <input
            value={referer}
            onChange={(event) => setReferer(event.target.value)}
            placeholder='Referer (istəyə görə)'
            aria-label='Referer'
            className='h-10 min-w-0 rounded-lg border bg-background px-3 text-sm'
          />
          <input
            value={hours}
            onChange={(event) => setHours(event.target.value)}
            placeholder='09:00-10:00, 19:00-22:00'
            aria-label='Aktiv saatlar'
            className='h-10 min-w-0 rounded-lg border bg-background px-3 text-sm'
          />
          <button
            type='submit'
            disabled={addMutation.isPending}
            className='inline-flex h-10 items-center justify-center gap-1 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground disabled:opacity-60'
          >
            <Plus className='h-4 w-4' />
            Əlavə et
          </button>
        </form>
        {formError ? <p className='mt-2 text-sm text-destructive'>{formError}</p> : null}

        <div className='mt-4 divide-y'>
          {channels.map((channel) => (
            <div key={channel.id} className='flex flex-wrap items-start justify-between gap-3 py-3'>
              <div className='min-w-0 flex-1'>
                <div className='flex flex-wrap items-center gap-2'>
                  <span className='font-semibold'>{channel.name}</span>
                  {!channel.active ? (
                    <span className='rounded-full bg-muted px-2 py-0.5 text-xs'>dayandırılıb</span>
                  ) : null}
                  {heartbeat?.recording?.includes(channel.name) ? (
                    <span className='rounded-full bg-success/15 px-2 py-0.5 text-xs text-success'>
                      indi yazılır
                    </span>
                  ) : null}
                </div>
                <div className='truncate text-xs text-muted-foreground'>{channel.stream_url}</div>
                <div className='mt-1 text-xs text-muted-foreground'>
                  Saatlar: {channel.active_hours || 'gün boyu'} ({hoursPerDay(channel.active_hours)} saat/gün,
                  ~{usd(hoursPerDay(channel.active_hours) * 30 * usdPerHour)}/ay) · Son hissə:{' '}
                  {formatDate(channel.last_segment_at)}
                </div>
                {channel.last_error ? (
                  <div className='mt-1 text-xs text-destructive'>
                    Xəta ({formatDate(channel.last_error_at)}): {channel.last_error}
                  </div>
                ) : null}
              </div>
              <div className='flex gap-2'>
                <button
                  type='button'
                  onClick={() => editHours(channel)}
                  className='rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-muted'
                >
                  Saatlar
                </button>
                <button
                  type='button'
                  onClick={() =>
                    updateMutation.mutate({ id: channel.id, patch: { active: !channel.active } })
                  }
                  className='rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-muted'
                >
                  {channel.active ? 'Dayandır' : 'Davam et'}
                </button>
                <button
                  type='button'
                  aria-label='Sil'
                  onClick={() => {
                    if (window.confirm(`${channel.name} silinsin? Onun mətnləri də silinəcək.`))
                      deleteMutation.mutate(channel.id)
                  }}
                  className='rounded-lg border px-2 py-1.5 text-destructive hover:bg-destructive/10'
                >
                  <Trash2 className='h-4 w-4' />
                </button>
              </div>
            </div>
          ))}
          {!channels.length && !isLoading ? (
            <p className='py-3 text-sm text-muted-foreground'>Kanal yoxdur.</p>
          ) : null}
        </div>
      </section>

      <section className='rounded-lg border bg-card p-4 md:p-5'>
        <h2 className='text-lg font-semibold'>Son mətnlər</h2>
        <p className='mt-1 text-xs text-muted-foreground'>
          Tanınma keyfiyyətini yoxlamaq üçün. Uyğunluq olmayan mətnlər 7 gün, olanlar 31 gün saxlanır.
        </p>
        <div className='mt-3 divide-y'>
          {(data?.segments ?? []).map((segment) => (
            <div key={segment.id} className='py-2 text-sm'>
              <button
                type='button'
                onClick={() => setOpenSegment(openSegment === segment.id ? null : segment.id)}
                className='flex w-full flex-wrap items-center gap-2 text-left'
              >
                <span className='font-medium'>{channelNames.get(segment.channel_id) ?? '—'}</span>
                <span className='text-muted-foreground'>
                  {formatDate(segment.started_at)} · {Math.round(segment.duration_seconds / 60)} dəq ·{' '}
                  {segment.transcript.length} simvol
                </span>
                {segment.item_id ? (
                  <span className='rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary'>
                    açar söz tapıldı
                  </span>
                ) : null}
              </button>
              <p className={`mt-1 text-muted-foreground ${openSegment === segment.id ? '' : 'line-clamp-2'}`}>
                {segment.transcript || '(nitq yoxdur)'}
              </p>
            </div>
          ))}
          {!data?.segments.length && !isLoading ? (
            <p className='py-3 text-sm text-muted-foreground'>Hələ mətn yoxdur.</p>
          ) : null}
        </div>
      </section>
    </div>
  )
}

function BudgetForm({
  budget,
  usdPerHour,
  disabled,
  onSave,
}: {
  budget: number
  usdPerHour: number
  disabled: boolean
  onSave: (patch: Partial<BroadcastSettings>) => void
}) {
  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const nextBudget = Number(form.get('budget'))
    const nextRate = Number(form.get('rate'))
    if (Number.isFinite(nextBudget) && nextBudget >= 0 && Number.isFinite(nextRate) && nextRate >= 0)
      onSave({ monthly_budget_usd: nextBudget, usd_per_hour: nextRate })
  }
  return (
    <form key={`${budget}-${usdPerHour}`} onSubmit={submit} className='grid gap-2'>
      <label className='grid gap-1 text-sm font-medium'>
        Aylıq büdcə ($)
        <input
          name='budget'
          type='number'
          min={0}
          step={1}
          defaultValue={budget}
          className='h-10 rounded-lg border bg-background px-3 text-sm font-normal'
        />
      </label>
      <label className='grid gap-1 text-sm font-medium'>
        STT qiyməti ($ / saat)
        <input
          name='rate'
          type='number'
          min={0}
          step={0.01}
          defaultValue={usdPerHour}
          className='h-10 rounded-lg border bg-background px-3 text-sm font-normal'
        />
      </label>
      <button
        type='submit'
        disabled={disabled}
        className='h-10 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground disabled:opacity-60'
      >
        Saxla
      </button>
    </form>
  )
}

export const Route = createFileRoute('/(auth)/admin/tv')({
  component: TvAdminPage,
})
