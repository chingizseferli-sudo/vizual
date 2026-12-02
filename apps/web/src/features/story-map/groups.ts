import { t } from '@/lib/i18n'

// Headlines of one story are close in time; the same words weeks later are a new story.
const STORY_WINDOW_MS = 72 * 60 * 60 * 1000
const STORY_MIN_SHARED_WORDS = 3
const STORY_MIN_OVERLAP = 0.7
const STORY_MIN_DISTINCT_SHARED_WORDS = 2
// Outlets that report the same event within hours of each other word it differently
// ("kimyəvi təhlükə" / "insident"), so close in time a smaller overlap is enough.
const STORY_CLOSE_MS = 6 * 60 * 60 * 1000
const STORY_CLOSE_MIN_OVERLAP = 0.5
// Two stories that grew separately are one story when their typical words agree.
const STORY_MERGE_WINDOW_MS = 12 * 60 * 60 * 1000
const STORY_MERGE_MIN_SHARED_WORDS = 3
const STORY_MERGE_MIN_OVERLAP = 0.6
// Stories that started within hours of each other need less to be one event.
const STORY_MERGE_CLOSE_MIN_SHARED_WORDS = 3
const STORY_MERGE_CLOSE_MIN_OVERLAP = 0.4
const STORY_MERGE_BURST_MIN_MEMBERS = 2
const STORY_MERGE_MAX_PASSES = 3
// A word in more than this share of all headlines ("yeni", "təyin", "direktor") says nothing about the story,
// when it is also used again and again on several days besides its busiest one.
const STORY_COMMON_WORD_SHARE = 0.04
const STORY_COMMON_WORD_MIN_ITEMS = 20
const STORY_COMMON_WORD_MIN_DAILY = 3
const STORY_COMMON_WORD_MIN_OTHER_DAYS = 2
// A word almost only used on one day is the news of the moment ("ADPU" on the day of an incident there).
const STORY_BURST_MIN_SPAN_DAYS = 3
const STORY_BURST_MIN_ITEMS = 3
const STORY_BURST_PEAK_SHARE = 0.8
const DAY_MS = 24 * 60 * 60 * 1000

// One row of my_story_matches(): a match with the article fields it groups by.
export type StoryMatchRow = {
  id: string
  item_id: string
  matched_keyword: string | null
  created_at: string | null
  title: string | null
  url: string | null
  published_at: string | null
  detected_at: string | null
}

export type StoryItem = {
  id: string
  title: string
  normalizedTitle: string
  words: Set<string>
  source: string
  url: string
  // When the article was published; falls back to when the bot found it.
  detectedAt: string | null
  keyword: string
}

export type StoryGroup = {
  key: string
  title: string
  firstSource: string
  firstDetectedAt: string | null
  totalCoverage: number
  uniqueSourceCount: number
  spreadMinutes: number | null
  coverageLevel: string
  items: StoryItem[]
}

function decodeHtml(text: string) {
  if (typeof document === 'undefined') return text
  const textarea = document.createElement('textarea')
  textarea.innerHTML = text
  return textarea.value
}

function cleanTitle(title: string | null | undefined) {
  return decodeHtml(title || '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function normalizeTitle(title: string) {
  return title
    .toLocaleLowerCase('az-AZ')
    .replace(/[“”"'.:,;!?()[\]{}<>/\\|_-]+/g, ' ')
    .replace(/\b\d{1,2}[:.]\d{2}\b/g, ' ')
    .replace(/\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function getHost(url: string | null | undefined) {
  if (!url) return t("Mənbə yoxdur")

  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

// Some sites publish a date without a time, which is stored as midnight in Baku.
// That is not when the article appeared, so it must not win over the detection time.
const bakuClock = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Baku',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

function isBakuMidnight(ms: number) {
  return bakuClock.format(new Date(ms)) === '00:00'
}

// Order by when the site published the article. The bot's detection time
// depends on its crawl order and on blocked sites, so it only backs up a
// missing or implausible publish time (empty, or later than detection).
function getDetectedAt(row: StoryMatchRow) {
  const found = row.detected_at || row.created_at || null
  const published = row.published_at || null
  if (!published) return found
  if (!found) return published

  const publishedMs = new Date(published).getTime()
  const foundMs = new Date(found).getTime()
  if (!Number.isFinite(publishedMs)) return found
  if (isBakuMidnight(publishedMs) && timeMs(found) > publishedMs) return found
  if (Number.isFinite(foundMs) && publishedMs > foundMs + 5 * 60 * 1000) {
    return found
  }
  return published
}

// Word stems (first 5 letters) so Azerbaijani case endings do not split a story.
function titleWords(normalizedTitle: string) {
  return new Set(
    normalizedTitle
      .split(' ')
      .filter((word) => word.length > 2)
      .map((word) => word.slice(0, 5))
  )
}

function sharedWordCount(a: Set<string>, b: Set<string>) {
  let shared = 0
  for (const word of a) if (b.has(word)) shared += 1
  return shared
}

// `words` are all headline words, `distinct` the ones left after dropping common words.
type StoryWords = { words: Set<string>; distinct: Set<string> }

function sameStory(a: StoryWords, b: StoryWords, gapMs: number) {
  // Two headlines that differ only in a place or a name ("Bakıda müəllim vəfat etdi"
  // vs "Beyləqanda müəllim vəfat edib") share generic words but are different stories,
  // so enough of the shared words must be uncommon ones.
  const distinctShared = sharedWordCount(a.distinct, b.distinct)
  if (distinctShared < STORY_MIN_DISTINCT_SHARED_WORDS) return false
  if (sharedWordCount(a.words, b.words) < STORY_MIN_SHARED_WORDS) return false
  const minOverlap =
    gapMs <= STORY_CLOSE_MS ? STORY_CLOSE_MIN_OVERLAP : STORY_MIN_OVERLAP
  return (
    distinctShared / Math.min(a.distinct.size, b.distinct.size) >= minOverlap
  )
}

export function timeMs(value: string | null) {
  const ms = value ? new Date(value).getTime() : NaN
  return Number.isFinite(ms) ? ms : 0
}

export function minutesBetween(start: string | null, end: string | null) {
  if (!start || !end) return null
  const diff = new Date(end).getTime() - new Date(start).getTime()
  if (!Number.isFinite(diff) || diff < 0) return null
  return Math.round(diff / 60000)
}

function getCoverageLevel(count: number) {
  if (count >= 20) return t("Yüksək")
  if (count >= 8) return t("Orta")
  return t("Aşağı")
}

type Cluster = { members: StoryItem[]; startMs: number }

// The words most members of a story use: they describe the story, while a word
// only one outlet used may be that outlet's own wording.
function storySignature(
  members: StoryItem[],
  wordsOf: Map<StoryItem, StoryWords>
) {
  const counts = new Map<string, number>()
  for (const member of members)
    for (const word of (wordsOf.get(member) as StoryWords).distinct)
      counts.set(word, (counts.get(word) || 0) + 1)
  const needed = members.length < 2 ? 1 : Math.max(2, Math.ceil(members.length * 0.3))
  const signature = new Set<string>()
  for (const [word, count] of counts) if (count >= needed) signature.add(word)
  return signature
}

// Headlines of a big story are worded in several ways, so the first pass can
// leave it as two stories. Merge stories that started within hours of each other
// and whose typical words overlap.
function mergeClusters(
  clusters: Cluster[],
  wordsOf: Map<StoryItem, StoryWords>,
  burst: Set<string>
): Cluster[] {
  let current = clusters
  for (let pass = 0; pass < STORY_MERGE_MAX_PASSES; pass += 1) {
    const signatures = current.map((cluster) =>
      storySignature(cluster.members, wordsOf)
    )
    const byWord = new Map<string, number[]>()
    signatures.forEach((signature, index) => {
      for (const word of signature) {
        const list = byWord.get(word)
        if (list) list.push(index)
        else byWord.set(word, [index])
      }
    })

    const parent = current.map((_, index) => index)
    const root = (index: number): number => {
      while (parent[index] !== index) {
        parent[index] = parent[parent[index]]
        index = parent[index]
      }
      return index
    }

    for (let i = 0; i < current.length; i += 1) {
      const shared = new Map<number, number>()
      for (const word of signatures[i])
        for (const j of byWord.get(word) ?? [])
          if (j > i) shared.set(j, (shared.get(j) || 0) + 1)
      for (const [j, count] of shared) {
        const gapMs = Math.abs(current[i].startMs - current[j].startMs)
        if (gapMs > STORY_MERGE_WINDOW_MS) continue
        const close = gapMs <= STORY_CLOSE_MS
        // The news of the moment ("Pedaqoji" on the day of an incident there) links two
        // sizeable stories within hours even when they share little else.
        const sharesBurst =
          close &&
          current[i].members.length >= STORY_MERGE_BURST_MIN_MEMBERS &&
          current[j].members.length >= STORY_MERGE_BURST_MIN_MEMBERS &&
          [...signatures[i]].some(
            (word) => signatures[j].has(word) && burst.has(word)
          )
        if (!sharesBurst) {
          const minShared = close
            ? STORY_MERGE_CLOSE_MIN_SHARED_WORDS
            : STORY_MERGE_MIN_SHARED_WORDS
          const minOverlap = close
            ? STORY_MERGE_CLOSE_MIN_OVERLAP
            : STORY_MERGE_MIN_OVERLAP
          if (count < minShared) continue
          const smaller = Math.min(signatures[i].size, signatures[j].size)
          if (count / smaller < minOverlap) continue
        }
        const a = root(i)
        const b = root(j)
        if (a !== b) parent[Math.max(a, b)] = Math.min(a, b)
      }
    }

    const merged = new Map<number, Cluster>()
    current.forEach((cluster, index) => {
      const key = root(index)
      const target = merged.get(key)
      if (!target) merged.set(key, { members: [...cluster.members], startMs: cluster.startMs })
      else {
        target.members.push(...cluster.members)
        target.startMs = Math.min(target.startMs, cluster.startMs)
      }
    })
    if (merged.size === current.length) break
    current = [...merged.values()].map((cluster) => ({
      ...cluster,
      members: cluster.members.sort(
        (a, b) => timeMs(a.detectedAt) - timeMs(b.detectedAt)
      ),
    }))
  }
  return current
}

export function buildStoryGroups(rows: StoryMatchRow[]): StoryGroup[] {
  // One article can match several keywords and may be stored under several
  // URLs: count it once per site and headline and keep every keyword.
  const unique = new Map<string, StoryItem>()

  for (const row of rows) {
    const title = cleanTitle(row.title)
    const url = row.url || ''
    if (!title || !url) continue

    const source = getHost(url)
    const normalizedTitle = normalizeTitle(title)
    const keyword = row.matched_keyword || t("Açar söz")
    const key = `${source}|${normalizedTitle}`
    const existing = unique.get(key)

    if (existing) {
      const keywords = existing.keyword.split(', ')
      if (!keywords.includes(keyword)) existing.keyword += `, ${keyword}`
      const at = getDetectedAt(row)
      if (timeMs(at) && (!existing.detectedAt || timeMs(at) < timeMs(existing.detectedAt))) {
        existing.detectedAt = at
      }
      continue
    }

    unique.set(key, {
      id: row.id,
      title,
      normalizedTitle,
      words: titleWords(normalizedTitle),
      source,
      url,
      detectedAt: getDetectedAt(row),
      keyword,
    })
  }

  // Cluster by shared headline words, oldest first, within a time window.
  const items = [...unique.values()].sort(
    (a, b) => timeMs(a.detectedAt) - timeMs(b.detectedAt)
  )

  // Words that appear in many unrelated headlines must not join stories.
  const common = new Set<string>()
  const burst = new Set<string>()
  if (items.length >= STORY_COMMON_WORD_MIN_ITEMS) {
    // How often each word appears per day.
    const perDay = new Map<string, Map<number, number>>()
    const allDays = new Set<number>()
    for (const item of items) {
      const day = Math.floor(timeMs(item.detectedAt) / DAY_MS)
      allDays.add(day)
      for (const word of item.words) {
        const counts = perDay.get(word)
        if (!counts) perDay.set(word, new Map([[day, 1]]))
        else counts.set(day, (counts.get(day) || 0) + 1)
      }
    }
    for (const [word, counts] of perDay) {
      const values = [...counts.values()]
      const total = values.reduce((sum, value) => sum + value, 0)
      const peak = Math.max(...values)
      // Filler: used again and again on several days besides its busiest one, so a
      // big event that fills the busiest day cannot turn its own words into filler.
      const otherBusyDays = values.filter(
        (value) => value >= STORY_COMMON_WORD_MIN_DAILY
      ).length - (peak >= STORY_COMMON_WORD_MIN_DAILY ? 1 : 0)
      if (
        total / items.length > STORY_COMMON_WORD_SHARE &&
        otherBusyDays >= STORY_COMMON_WORD_MIN_OTHER_DAYS
      )
        common.add(word)
      // The news of the moment: nearly all of its use falls on one day.
      else if (
        allDays.size >= STORY_BURST_MIN_SPAN_DAYS &&
        total >= STORY_BURST_MIN_ITEMS &&
        peak / total >= STORY_BURST_PEAK_SHARE
      )
        burst.add(word)
    }
  }
  const wordsOf = new Map<StoryItem, StoryWords>(
    items.map((item) => [
      item,
      {
        words: item.words,
        distinct: new Set([...item.words].filter((word) => !common.has(word))),
      },
    ])
  )

  // A headline joins a story only if it resembles most of its members, so a
  // chain of look-alikes cannot glue different stories together. It joins
  // the oldest such story. Only stories holding one of its uncommon words can
  // qualify (sameStory needs shared uncommon words), so those are looked up
  // by word instead of comparing the headline with every story.
  const clusters: Cluster[] = []
  const clustersByWord = new Map<string, number[]>()

  for (const item of items) {
    const mine = wordsOf.get(item) as StoryWords
    const itemMs = timeMs(item.detectedAt)
    const candidates = new Set<number>()
    for (const word of mine.distinct)
      for (const index of clustersByWord.get(word) ?? []) candidates.add(index)

    let joined: number | undefined
    for (const index of [...candidates].sort((a, b) => a - b)) {
      const cluster = clusters[index]
      if (Math.abs(itemMs - cluster.startMs) > STORY_WINDOW_MS) continue
      const similar = cluster.members.filter((member) =>
        sameStory(
          mine,
          wordsOf.get(member) as StoryWords,
          Math.abs(itemMs - timeMs(member.detectedAt))
        )
      ).length
      if (similar >= Math.floor(cluster.members.length / 2) + 1) {
        joined = index
        break
      }
    }

    if (joined === undefined) {
      joined = clusters.length
      clusters.push({ members: [item], startMs: itemMs })
    } else {
      clusters[joined].members.push(item)
    }
    for (const word of mine.distinct) {
      const indexes = clustersByWord.get(word)
      if (!indexes) clustersByWord.set(word, [joined])
      else if (indexes[indexes.length - 1] !== joined) indexes.push(joined)
    }
  }

  return mergeClusters(clusters, wordsOf, burst)
    .map(({ members: sorted }, index) => {
      const first = sorted[0]
      const last = sorted[sorted.length - 1]
      const sources = new Set(sorted.map((item) => item.source))
      const spreadMinutes = minutesBetween(
        first?.detectedAt || null,
        last?.detectedAt || null
      )

      return {
        key: `${index}-${first.normalizedTitle.slice(0, 40)}`,
        title: first?.title || t("Xəbər mövzusu"),
        firstSource: first?.source || '-',
        firstDetectedAt: first?.detectedAt || null,
        totalCoverage: sorted.length,
        uniqueSourceCount: sources.size,
        spreadMinutes,
        coverageLevel: getCoverageLevel(sources.size),
        items: sorted,
      } satisfies StoryGroup
    })
    .filter((group) => group.uniqueSourceCount >= 2)
    .sort((a, b) => {
      if (b.uniqueSourceCount !== a.uniqueSourceCount)
        return b.uniqueSourceCount - a.uniqueSourceCount
      if (b.totalCoverage !== a.totalCoverage)
        return b.totalCoverage - a.totalCoverage
      return timeMs(b.firstDetectedAt) - timeMs(a.firstDetectedAt)
    })
}
