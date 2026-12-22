import { createClient } from '@supabase/supabase-js'
import { describe, expect, it, vi } from 'vitest'

const requests: { url: string; body: unknown }[] = []

vi.mock('@/lib/supabase', () => ({
  supabase: createClient('https://mock.supabase.test', 'anon', {
    auth: { persistSession: false, autoRefreshToken: false },
    global: {
      fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
        requests.push({ url: String(input), body: JSON.parse(String(init?.body)) })
        return Response.json([
          {
            id: 'alert-1',
            match_id: 'match-1',
            channel: 'web',
            recipient: 'admin',
            status: 'new',
            sent_at: '2026-12-22T10:00:00+00:00',
            matched_keyword: 'təhsil',
            title: 'Xəbər',
            url: 'https://example.az/1',
          },
        ])
      },
    },
  }),
}))

const { customerAlertsQuery } = await import('./alerts')

describe('customerAlertsQuery', () => {
  it('asks the database function for the newest alerts and keeps the row shape', async () => {
    const { alerts, error } = await customerAlertsQuery(300)

    expect(error).toBeNull()
    expect(requests).toEqual([
      { url: 'https://mock.supabase.test/rest/v1/rpc/my_alerts', body: { p_limit: 300 } },
    ])
    expect(alerts).toEqual([
      {
        id: 'alert-1',
        match_id: 'match-1',
        channel: 'web',
        recipient: 'admin',
        status: 'new',
        sent_at: '2026-12-22T10:00:00+00:00',
        monitor_matches: {
          id: 'match-1',
          matched_keyword: 'təhsil',
          monitored_items: { title: 'Xəbər', url: 'https://example.az/1' },
        },
      },
    ])
  })
})
