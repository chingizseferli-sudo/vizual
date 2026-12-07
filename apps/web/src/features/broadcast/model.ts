// TV broadcast channels: active hours are Baku-time windows,
// "09:00-10:00, 19:00-22:00"; empty means around the clock.
// Same format as the broadcast_channels.active_hours check and the worker.

const WINDOW = /^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-4]):([0-5]\d)$/

function windows(text: string): Array<[number, number]> | null {
  const parts = text
    .split(',')
    .map((part) => part.replace(/\s+/g, ''))
    .filter(Boolean)
  const result: Array<[number, number]> = []
  for (const part of parts) {
    const match = WINDOW.exec(part)
    if (!match) return null
    const [, h1, m1, h2, m2] = match.map(Number)
    result.push([h1 * 60 + m1, h2 * 60 + m2])
  }
  return result
}

export function normalizeActiveHours(text: string): string | null {
  const parsed = windows(text)
  if (!parsed) return null
  return text
    .split(',')
    .map((part) => part.replace(/\s+/g, ''))
    .filter(Boolean)
    .join(', ')
}

// Recorded hours per day; a window may cross midnight (23:00-01:00).
export function hoursPerDay(text: string): number {
  const parsed = windows(text)
  if (!parsed) return 0
  if (parsed.length === 0) return 24
  const minutes = parsed.reduce(
    (sum, [start, end]) => sum + (end >= start ? end - start : 24 * 60 - start + end),
    0
  )
  return Math.min(24, minutes / 60)
}

// Speech-to-text cost of a month (30 days) for these channels.
export function monthlyCostUsd(activeHours: string[], usdPerHour: number): number {
  return activeHours.reduce((sum, hours) => sum + hoursPerDay(hours) * 30 * usdPerHour, 0)
}
