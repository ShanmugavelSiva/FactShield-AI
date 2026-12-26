export function formatDate(value, unknown = 'Date unknown') {
  if (!value) return unknown
  // A date without a time must not move to another day in the reader's time zone.
  const dateOnly = value.length === 10
  return new Date(value).toLocaleDateString(undefined, { dateStyle: 'medium', ...(dateOnly && { timeZone: 'UTC' }) })
}

export const extraction = {
  FULL_ARTICLE: { label: 'Full article read', good: true },
  HEADLINE_ONLY: { label: 'Headline only' },
  EXTRACTION_FAILED: { label: 'Could not be read' },
  ACCESS_RESTRICTED: { label: 'Publisher does not allow automatic reading' },
  UNSUPPORTED_FORMAT: { label: 'Not a web article' },
}

export function download(text, filename, type) {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
