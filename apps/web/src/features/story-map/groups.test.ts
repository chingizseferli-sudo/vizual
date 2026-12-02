import { describe, expect, it } from 'vitest'
import { buildStoryGroups, type StoryMatchRow } from './groups'

let counter = 0
function row(title: string, host: string, iso: string, publishedAt?: string): StoryMatchRow {
  counter += 1
  return {
    id: String(counter),
    item_id: String(counter),
    matched_keyword: 'universitet',
    created_at: iso,
    title,
    url: `https://${host}/news/${counter}`,
    published_at: publishedAt ?? iso,
    detected_at: iso,
  }
}

const at = (minutes: number) =>
  new Date(Date.UTC(2026, 11, 2, 6, 0) + minutes * 60000).toISOString()

// Four earlier days of ordinary news, so everyday words are known to be everyday words.
function backgroundDays(): StoryMatchRow[] {
  const titles = [
    'Universitetdə qəbul imtahanı keçirildi',
    'Tələbələr üçün yeni güzəştlər',
    'Universitetdə konfrans keçirildi',
    'Müəllim vəfat etdi',
    'Tanınmış müəllim vəfat edib',
    'Tələbələr yataqxana haqqında danışdı',
    'Universitetdə yeni fakültə açıldı',
    'Müəllim və tələbələr aksiya keçirdi',
    'Universitetdə imtahan nəticələri açıqlandı',
    'Tələbə vəfat etdi',
    'Universitet reytinqi açıqlandı',
    'Müəllimlərin maaşı artırılır',
    'Tələbə krediti haqqında qərar',
    'Universitetlər üçün yeni qaydalar',
  ]
  const rows: StoryMatchRow[] = []
  for (let day = 1; day <= 4; day += 1)
    titles.forEach((title, i) =>
      rows.push(row(title, `old${i}-${day}.az`, new Date(Date.UTC(2026, 10, 27 + day, 5 + i)).toISOString()))
    )
  return rows
}

describe('buildStoryGroups', () => {
  it('keeps one event together when outlets word it differently', () => {
    const rows = [
      ...backgroundDays(),
      row('Universitetlərdən birində kimyəvi təhlükə: Tələbələr təxliyə edildilər', 'a1.az', at(35)),
      row('Universitetdə kimyəvi təhlükə, tələbələr təxliyə olundu', 'a2.az', at(38)),
      row('Kimyəvi təhlükə: universitetdən tələbələr təxliyə edildi', 'a3.az', at(41)),
      row('Pedaqoji Universitetdə insident - Tələbələr təxliyə edildi', 'b1.az', at(40)),
      row('Pedaqoji Universitetdə insident: tələbələr təxliyə olunub', 'b2.az', at(44)),
      row('Pedaqoji Universitetdə insident baş verib, tələbələr təxliyə edilib', 'b3.az', at(52)),
      row('Pedaqoji Universitetinin əsas tədris binasında dərs prosesinin dayandırılmasının səbəbi açıqlanıb', 'h1.az', at(97)),
      row('Pedaqoji Universitetdə dərs prosesinin dayandırılmasının səbəbi açıqlandı', 'h2.az', at(100)),
    ]
    const groups = buildStoryGroups(rows)
    const event = groups.filter((group) =>
      group.items.some((item) => item.title.includes('kimyəvi'))
    )
    expect(event).toHaveLength(1)
    expect(event[0].uniqueSourceCount).toBe(8)
  })

  it('keeps similar headlines about different places apart', () => {
    const groups = buildStoryGroups([
      row('Bakıda müəllim vəfat etdi', 'x1.az', at(10)),
      row('Beyləqanda müəllim vəfat edib', 'x2.az', at(20)),
    ])
    expect(groups).toHaveLength(0)
  })

  it('does not treat a date without a time as the first report', () => {
    const midnightBaku = new Date(Date.UTC(2026, 11, 1, 20, 0)).toISOString()
    const groups = buildStoryGroups([
      row('Pedaqoji Universitetdə insident - Tələbələr təxliyə edildi', 'late.az', at(50), midnightBaku),
      row('Pedaqoji Universitetdə insident: tələbələr təxliyə olunub', 'early.az', at(35)),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0].firstSource).toBe('early.az')
  })
})
