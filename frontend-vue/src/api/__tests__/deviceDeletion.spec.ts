import { describe, it, expect, vi } from 'vitest'
import { deleteDeviceWithNested, fetchDeviceDeletionPlan } from '../deviceDeletion'

function stubFetch(body: unknown) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('deviceDeletion', () => {
  it('предпросмотр — GET /devices/{id}/deletion-preview, а не общий ресурс', async () => {
    const plan = { device: { id: 'd1', label: 'srv', serial_number: 'SN' }, delete: [], detach: [], blockers: [], can_delete: true }
    const fetchMock = stubFetch(plan)

    expect(await fetchDeviceDeletionPlan('d1')).toEqual(plan)

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain('/devices/d1/deletion-preview')
    expect(url).not.toContain('/resources/')
    expect(init?.method ?? 'GET').toBe('GET')
  })

  it('удаление — DELETE /devices/{id}; id экранируется', async () => {
    const fetchMock = stubFetch({ status: 'deleted', id: 'a/b' })

    await deleteDeviceWithNested('a/b')

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain('/devices/a%2Fb')
    expect(url).not.toContain('/resources/')
    expect(init?.method).toBe('DELETE')
  })
})
