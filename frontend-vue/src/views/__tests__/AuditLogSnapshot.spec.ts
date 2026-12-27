import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AuditLogView from '../AuditLogView.vue'
import { saveBlob } from '../../api/saveBlob'
import { useCatalogsStore } from '../../stores/catalogs'
import { useToast } from '../../composables/useToast'

vi.mock('../../api/saveBlob', () => ({ saveBlob: vi.fn() }))

const entry = (id: string, has_snapshot: boolean) => ({
  id,
  entity_type: 'information-systems',
  entity_id: `${id}-entity-0000`,
  action: 'DELETE',
  details: 'Удаление записи',
  created_at: '2026-12-26T10:00:00+00:00',
  actor_id: null,
  actor_username: null,
  actor_ip: null,
  has_snapshot,
})

async function mountView(snapshotStatus = 200) {
  const page = { items: [entry('a1', true), entry('b2', false)], total: 2, offset: 0, limit: 10, summary: { total: 2, by_action: {} }, entity_types: [] }
  const fetchMock = vi.fn(async (url: string) => {
    if (!url.endsWith('/snapshot')) return new Response(JSON.stringify(page))
    const body = snapshotStatus === 200 ? { record: {} } : { detail: 'Снимок не найден' }
    return new Response(JSON.stringify(body), { status: snapshotStatus })
  })
  vi.stubGlobal('fetch', fetchMock)
  useCatalogsStore().loaded = true
  const wrapper = mount(AuditLogView)
  await flushPromises()
  return { wrapper, fetchMock }
}

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
  useToast().toasts.length = 0
  vi.mocked(saveBlob).mockClear()
})

describe('AuditLogView.vue — снимок удалённого', () => {
  it('кнопка есть только у записи со снимком и сохраняет файл', async () => {
    const { wrapper, fetchMock } = await mountView()
    expect(wrapper.findAll('.snapshot-btn')).toHaveLength(1)

    await wrapper.find('.snapshot-btn').trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenLastCalledWith('/api/v1/audit-log/a1/snapshot')
    expect(saveBlob).toHaveBeenCalledWith(expect.anything(), 'удалённое-a1-entit.json')
  })

  it('ошибка сервера показывается уведомлением, файл не сохраняется', async () => {
    const { wrapper } = await mountView(404)

    await wrapper.find('.snapshot-btn').trigger('click')
    await flushPromises()

    expect(saveBlob).not.toHaveBeenCalled()
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'error', message: 'Снимок не найден' })
  })
})
