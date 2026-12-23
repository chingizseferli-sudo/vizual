/** One quoted CSV cell. Text that starts like a formula gets an apostrophe, so spreadsheets show it as written. */
export function csvCell(value: string | number | null | undefined) {
  let text = String(value ?? '')
  if (typeof value === 'string' && /^[=+\-@\t\r]./.test(text)) text = `'${text}`
  return `"${text.replace(/"/g, '""')}"`
}
