import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AuditLogView from '../AuditLogView.vue'
import { useCatalogsStore } from '../../stores/catalogs'
import { useVMsStore } from '../../stores/vms'
import { useToast } from '../../composables/useToast'

const entry = {
  id: 'a1',
  entity_type: 'vms',
  entity_id: 'vm-1',
  action: 'DELETE',
  details: 'Удаление записи',
  created_at: '2026-12-26T10:00:00+00:00',
  actor_id: null,
  actor_username: null,
  actor_ip: null,
  has_snapshot: true,
}

async function mountView(status = 200, busy_addresses: string[] = [], duplicate_name: string | null = null) {
  const page = { items: [entry], total: 1, offset: 0, limit: 10, summary: { total: 1, by_action: {} }, entity_types: [] }
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url.endsWith('/restore')) {
        const body =
          status === 200 ? { rows: 4, skipped_links: 0, busy_addresses, duplicate_name } : { detail: { code: 'INTEGRITY_ERROR', message: 'Запись уже есть' } }
        return new Response(JSON.stringify(body), { status })
      }
      return new Response(JSON.stringify(url.includes('/audit-log') ? page : { items: [], total: 0 }))
    }),
  )
  useCatalogsStore().loaded = true
  const wrapper = mount(AuditLogView)
  await flushPromises()
  return { wrapper, calls }
}

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
  useToast().toasts.length = 0
})

describe('AuditLogView.vue — восстановление', () => {
  it('после подтверждения восстанавливает и сбрасывает кэши разделов', async () => {
    vi.stubGlobal(
      'confirm',
      vi.fn(() => true),
    )
    const { wrapper, calls } = await mountView()
    useVMsStore().loaded = true

    await wrapper.find('.restore-btn').trigger('click')
    await flushPromises()

    expect(calls).toContain('POST /api/v1/audit-log/a1/restore')
    expect(useVMsStore().loaded).toBe(false)
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'success', message: 'Восстановлено строк: 4' })
  })

  it('без подтверждения запрос не уходит; отказ сервера показывается как есть', async () => {
    const answer = vi.fn(() => false)
    vi.stubGlobal('confirm', answer)
    const { wrapper, calls } = await mountView(409)

    await wrapper.find('.restore-btn').trigger('click')
    expect(calls.some((c) => c.startsWith('POST'))).toBe(false)

    answer.mockReturnValue(true)
    await wrapper.find('.restore-btn').trigger('click')
    await flushPromises()
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'error', message: 'Запись уже есть' })
  })

  it('занятые за это время адреса показываются предупреждением', async () => {
    vi.stubGlobal(
      'confirm',
      vi.fn(() => true),
    )
    const { wrapper } = await mountView(200, ['10.6.6.6'])

    await wrapper.find('.restore-btn').trigger('click')
    await flushPromises()

    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'warning', message: expect.stringContaining('10.6.6.6') })
  })

  it('занятое за это время системное имя показывается предупреждением', async () => {
    vi.stubGlobal(
      'confirm',
      vi.fn(() => true),
    )
    const { wrapper } = await mountView(200, [], 'core-sw')

    await wrapper.find('.restore-btn').trigger('click')
    await flushPromises()

    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'warning', message: 'Системное имя «core-sw» теперь есть и у другого устройства' })
  })
})
