/** Editable dashboard announcement (Markdown, read at request time). */
export async function getOverview() {
  const response = await fetch('/api/content/overview', {
    cache: 'no-store',
    headers: { Accept: 'text/markdown' },
  })
  if (!response.ok) throw new Error('概览公告暂时无法加载')
  return response.text()
}
