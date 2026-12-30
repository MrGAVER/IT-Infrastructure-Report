import { afterEach, describe, expect, it, vi } from 'vitest'

async function load(content: string | null) {
  document.head.innerHTML = content === null ? '' : `<meta name="app-base" content="${content}" />`
  vi.resetModules()
  return import('../appBase')
}

afterEach(() => {
  document.head.innerHTML = ''
})

describe('префикс приложения', () => {
  it.each([null, ''])('без префикса пути не меняются (meta = %s)', async (content) => {
    const { withBase, iconHref } = await load(content)
    expect([withBase('/api/v1'), iconHref('i-edit')]).toEqual(['/api/v1', '/icons.svg#i-edit'])
  })

  it('префикс из <meta> дописывается без двойной косой черты', async () => {
    const { withBase, iconHref } = await load('/infra/')
    expect([withBase('/api/v1'), iconHref('i-edit')]).toEqual(['/infra/api/v1', '/infra/icons.svg#i-edit'])
  })

  it('запросы API и скачивание файлов идут под префиксом', async () => {
    await load('/infra')
    const fetchStub = vi.fn(async () => new Response('{}', { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchStub)
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
    const { api } = await import('../api/client')
    const { downloadFile } = await import('../api/downloadFile')

    await api.get('/health')
    await downloadFile('/api/v1/reports/download/r.xlsx', 'r.xlsx')

    expect(fetchStub.mock.calls.map((call) => (call as unknown[])[0])).toEqual(['/infra/api/v1/health', '/infra/api/v1/reports/download/r.xlsx'])
  })
})
