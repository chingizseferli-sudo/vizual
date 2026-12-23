import { describe, expect, it } from 'vitest'
import { csvCell } from './csv'

describe('csvCell', () => {
  it('quotes text and doubles inner quotes', () => {
    expect(csvCell('Neft "ucuzlaşdı"')).toBe('"Neft ""ucuzlaşdı"""')
    expect(csvCell(null)).toBe('""')
  })

  it('keeps formula-like text as text and leaves numbers and dashes alone', () => {
    expect(csvCell('=1+1')).toBe(`"'=1+1"`)
    expect(csvCell('@neft')).toBe(`"'@neft"`)
    expect(csvCell(-5)).toBe('"-5"')
    expect(csvCell('-')).toBe('"-"')
  })
})
