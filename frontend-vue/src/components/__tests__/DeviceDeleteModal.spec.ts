import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import DeviceDeleteModal from '../DeviceDeleteModal.vue'
import { useToast } from '../../composables/useToast'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'
import type { Device, DeviceDeletionPlan } from '../../api/types'

const device = { id: 'dev-1', serial_number: 'SN-1', system_name: 'srv-del' } as Device

const planOk: DeviceDeletionPlan = {
  device: { id: 'dev-1', label: 'srv-del', serial_number: 'SN-1' },
  delete: [
    { key: 'ports', label: 'Порты', count: 12, items: ['Gi0/1', 'Gi0/2'] },
    { key: 'connections', label: 'Подключения портов', count: 1, items: ['Gi0/1 → sw-nb (Gi0/24)'] },
  ],
  detach: [{ key: 'crypto_means', label: 'Средства криптозащиты', count: 1, items: ['СКЗИ-1'] }],
  blockers: [],
  can_delete: true,
  token: 'abc123',
}
const planBlocked: DeviceDeletionPlan = {
  ...planOk,
  blockers: [
    {
      key: 'vms',
      label: 'Виртуальные машины на устройстве',
      count: 2,
      items: ['vm-1', 'vm-2'],
      records: [
        { id: 'vm-id-1', name: 'vm-1' },
        { id: 'vm-id-2', name: 'vm-2' },
      ],
    },
  ],
  can_delete: false,
}

const calls: { url: string; method: string }[] = []
function stubApi(plan: DeviceDeletionPlan | null, deleteStatus = 200) {
  calls.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET' })
      if (init?.method === 'DELETE') {
        return new Response(
          JSON.stringify(
            deleteStatus === 200 ? { status: 'deleted', id: 'dev-1' } : { detail: { code: 'REFERENCED_BY_OTHER_RECORDS', message: 'Нельзя удалить: ВМ' } },
          ),
          {
            status: deleteStatus,
          },
        )
      }
      if (!plan) return new Response(JSON.stringify({ detail: 'Устройство не найдено' }), { status: 404 })
      return new Response(JSON.stringify(plan))
    }),
  )
}

async function open() {
  const wrapper = mount(DeviceDeleteModal, { props: { device } })
  await flushPromises()
  return wrapper
}
const button = (wrapper: Awaited<ReturnType<typeof open>>, text: string) => wrapper.findAll('button').find((b) => b.text() === text)!

beforeEach(() => {
  setActivePinia(createPinia())
  // Панель переноса читает устройства и справочники из сторов: сеть им не нужна.
  vi.spyOn(useDevicesStore(), 'ensureLoaded').mockResolvedValue()
  vi.spyOn(useCatalogsStore(), 'ensureLoaded').mockResolvedValue()
  useToast().toasts.length = 0
})

describe('DeviceDeleteModal', () => {
  it('показывает, что будет удалено и что отвяжется, с количеством и названиями', async () => {
    stubApi(planOk)
    const wrapper = await open()

    expect(wrapper.find('h2').text()).toBe('Удалить устройство «srv-del»?')
    const text = wrapper.text()
    expect(text).toContain('Порты: 12')
    expect(text).toContain('Gi0/1, Gi0/2 и ещё 10')
    expect(text).toContain('Подключения портов: 1')
    expect(text).toContain('Средства криптозащиты: 1')
    expect(wrapper.find('[aria-label="Мешает удалению"]').exists()).toBe(false)
    expect(button(wrapper, 'Удалить устройство').attributes('disabled')).toBeUndefined()
    expect(calls).toEqual([{ url: expect.stringContaining('/devices/dev-1/deletion-preview'), method: 'GET' }])
  })

  it('пока идёт загрузка предпросмотра, удалить нельзя', async () => {
    stubApi(planOk)
    const wrapper = mount(DeviceDeleteModal, { props: { device } })

    expect(wrapper.text()).toContain('Загрузка…')
    expect(button(wrapper, 'Удалить устройство').attributes('disabled')).toBeDefined()
    await flushPromises()
  })

  it('мешающие записи (ВМ) блокируют кнопку и объяснены', async () => {
    stubApi(planBlocked)
    const wrapper = await open()

    expect(wrapper.find('[aria-label="Мешает удалению"]').text()).toContain('Виртуальные машины на устройстве: 2')
    expect(button(wrapper, 'Удалить устройство').attributes('disabled')).toBeDefined()
    await button(wrapper, 'Удалить устройство').trigger('click')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('ошибка предпросмотра: сообщение, удалить нельзя', async () => {
    stubApi(null)
    const wrapper = await open()

    expect(wrapper.find('[role="alert"]').text()).toContain('Устройство не найдено')
    expect(button(wrapper, 'Удалить устройство').attributes('disabled')).toBeDefined()
  })

  it('подтверждение: DELETE /devices/{id} и событие deleted с устройством', async () => {
    stubApi(planOk)
    const wrapper = await open()

    await button(wrapper, 'Удалить устройство').trigger('click')
    await flushPromises()

    const del = calls.find((c) => c.method === 'DELETE')!
    expect(del.url).toMatch(/\/devices\/dev-1\?plan_token=abc123$/)
    expect(del.url).not.toContain('/resources/')
    expect(wrapper.emitted('deleted')).toEqual([[device]])
  })

  it('409 при удалении: окно остаётся открытым, сообщение сервера в уведомлении', async () => {
    stubApi(planOk, 409)
    const wrapper = await open()

    await button(wrapper, 'Удалить устройство').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('deleted')).toBeUndefined()
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'error', message: 'Нельзя удалить: ВМ' })
    expect(button(wrapper, 'Удалить устройство').attributes('disabled')).toBeUndefined()
  })

  it('«Отмена» и крестик закрывают окно, ничего не удаляя', async () => {
    stubApi(planOk)
    const wrapper = await open()

    await button(wrapper, 'Отмена').trigger('click')
    await wrapper.find('button[aria-label="Закрыть"]').trigger('click')

    expect(wrapper.emitted('close')).toHaveLength(2)
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })
})
