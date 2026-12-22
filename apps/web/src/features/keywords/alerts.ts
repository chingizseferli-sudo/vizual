import { t } from '@/lib/i18n'
import { supabase } from '@/lib/supabase'

export type CustomerAlertRow = {
  id: string
  match_id: string | null
  channel: string | null
  recipient: string | null
  status: string | null
  sent_at: string | null
  monitor_matches: {
    id: string
    matched_keyword: string | null
    monitored_items: {
      title: string | null
      url: string | null
    } | null
  } | null
}

export type CustomerAlertsData = {
  alerts: CustomerAlertRow[]
  errorMessage: string
}

type MyAlertRow = Omit<CustomerAlertRow, 'monitor_matches'> & {
  matched_keyword: string | null
  title: string | null
  url: string | null
}

// The signed-in customer's newest alerts (my_alerts in SQL), newest first. The
// database picks the owner's rows, so the request stays small however many exist.
export async function customerAlertsQuery(limit: number) {
  const { data, error } = await supabase.rpc('my_alerts', { p_limit: limit })
  const alerts = ((data || []) as MyAlertRow[]).map(
    ({ matched_keyword, title, url, ...alert }): CustomerAlertRow => ({
      ...alert,
      monitor_matches: alert.match_id
        ? { id: alert.match_id, matched_keyword, monitored_items: { title, url } }
        : null,
    })
  )
  return { alerts, error }
}

export async function fetchCustomerAlerts(): Promise<CustomerAlertsData> {
  const {
    data: { user },
    error: userError,
  } = await supabase.auth.getUser()

  if (userError || !user) {
    return {
      alerts: [],
      errorMessage: t("Sessiya tapılmadı. Zəhmət olmasa yenidən daxil olun."),
    }
  }

  const { alerts, error } = await customerAlertsQuery(300)
  if (error) {
    console.error('User alerts error:', error)
    return { alerts: [], errorMessage: t("Bildirişləri yükləmək mümkün olmadı.") }
  }

  return { alerts, errorMessage: '' }
}
