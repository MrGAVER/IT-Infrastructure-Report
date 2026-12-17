import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import DeviceDependentsPanel from '../DeviceDependentsPanel.vue'
import SearchableSelect from '../SearchableSelect.vue'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'
import { useToast } from '../../composables/useToast'
import type { Device, DeletionPlanEntry } from '../../api/types'

const ENTRIES: DeletionPlanEntry[] = [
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
  { key: 'containers', label: 'Контейнеры на устройстве', count: 1, items: ['ct-1'], records: [{ id: 'ct-id-1', name: 'ct-1' }] },
  { key: 'is_sources', label: 'Информационные системы, размещённые на устройстве', count: 1, items: ['ИС 1'], records: [{ id: 'is-id-1', name: 'ИС 1' }] },
]

const requests: { url: string; method: string; body: Record<string, unknown> | null }[] = []
function stubServer(status = 200) {
  requests.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      requests.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null })
      return status === 200
        ? new Response(JSON.stringify({ action: 'unbind', vms: 1, containers: 0, information_systems: 0 }))
        : new Response(JSON.stringify({ detail: 'Для размещения виртуальной машины можно выбрать только сервер или систему хранения' }), { status })
    }),
  )
}

function mountPanel() {
  return mount(DeviceDependentsPanel, { props: { deviceId: 'dev-a', entries: ENTRIES } })
}
const check = async (wrapper: ReturnType<typeof mountPanel>, label: string) => wrapper.find(`input[aria-label="${label}"]`).setValue(true)
const recordBox = (wrapper: ReturnType<typeof mountPanel>, name: string) =>
  wrapper
    .findAll('li label')
    .find((l) => l.text() === name)!
    .find('input')
const button = (wrapper: ReturnType<typeof mountPanel>, text: string) => wrapper.findAll('button').find((b) => b.text() === text)!

beforeEach(() => {
  setActivePinia(createPinia())
  const devices = useDevicesStore()
  vi.spyOn(devices, 'ensureLoaded').mockResolvedValue()
  vi.spyOn(useCatalogsStore(), 'ensureLoaded').mockResolvedValue()
  devices.all = [
    { id: 'dev-a', serial_number: 'SN-A', system_name: 'srv-a', device_type_id: 't-srv' },
    { id: 'dev-b', serial_number: 'SN-B', system_name: 'srv-b', device_type_id: 't-srv' },
    { id: 'dev-c', serial_number: 'SN-C', system_name: 'sw-c', device_type_id: 't-sw' },
  ] as Device[]
  useCatalogsStore().items['device-types'] = [
    { id: 't-srv', name: 'Сервер' },
    { id: 't-sw', name: 'Коммутатор' },
  ] as never
  useToast().toasts.length = 0
  stubServer()
})

describe('DeviceDependentsPanel', () => {
  it('пока ничего не выбрано, «Перенести» и «Отвязать» недоступны', () => {
    const wrapper = mountPanel()

    expect(wrapper.text()).toContain('Выбрано: 0')
    expect(button(wrapper, 'Перенести').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Отвязать').attributes('disabled')).toBeDefined()
  })

  it('«выбрать все» в группе отмечает все её записи и снимается повторным кликом', async () => {
    const wrapper = mountPanel()

    await check(wrapper, 'Выбрать все: Виртуальные машины на устройстве')
    expect(wrapper.text()).toContain('Выбрано: 2')
    expect(recordBox(wrapper, 'vm-1').element.checked).toBe(true)

    await wrapper.find('input[aria-label="Выбрать все: Виртуальные машины на устройстве"]').setValue(false)
    expect(wrapper.text()).toContain('Выбрано: 0')
  })

  it('«Отвязать»: POST /devices/{id}/dependents с выбранными записями по видам; затем resolved и уведомление', async () => {
    const wrapper = mountPanel()
    await check(wrapper, 'Выбрать все: Виртуальные машины на устройстве')
    await recordBox(wrapper, 'ct-1').setValue(true)
    await recordBox(wrapper, 'ИС 1').setValue(true)

    await button(wrapper, 'Отвязать').trigger('click')
    await flushPromises()

    expect(requests).toEqual([
      {
        url: expect.stringContaining('/devices/dev-a/dependents'),
        method: 'POST',
        body: { action: 'unbind', vm_ids: ['vm-id-1', 'vm-id-2'], container_ids: ['ct-id-1'], information_system_ids: ['is-id-1'] },
      },
    ])
    expect(wrapper.emitted('resolved')).toHaveLength(1)
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'success' })
    expect(wrapper.text()).toContain('Выбрано: 0')
  })

  it('«Перенести» требует устройство и отправляет его в target_device_id', async () => {
    const wrapper = mountPanel()
    await recordBox(wrapper, 'ct-1').setValue(true)
    expect(button(wrapper, 'Перенести').attributes('disabled')).toBeDefined()

    wrapper.findComponent(SearchableSelect).vm.$emit('update:modelValue', 'dev-c')
    await flushPromises()
    await button(wrapper, 'Перенести').trigger('click')
    await flushPromises()

    expect(requests[0].body).toEqual({ action: 'move', target_device_id: 'dev-c', vm_ids: [], container_ids: ['ct-id-1'], information_system_ids: [] })
    expect(wrapper.emitted('resolved')).toHaveLength(1)
  })

  it('целевое устройство: без ВМ — любое, кроме текущего; с ВМ — только серверы и системы хранения', async () => {
    const wrapper = mountPanel()
    const labels = () =>
      wrapper
        .findComponent(SearchableSelect)
        .props('options')
        .map((o: { label: string }) => o.label)

    await recordBox(wrapper, 'ct-1').setValue(true)
    expect(labels()).toEqual(['srv-b', 'sw-c'])

    await recordBox(wrapper, 'vm-1').setValue(true)
    expect(labels()).toEqual(['srv-b'])
  })

  it('ошибка сервера: сообщение в уведомлении, выбор сохраняется, resolved не отправляется', async () => {
    stubServer(422)
    const wrapper = mountPanel()
    await recordBox(wrapper, 'vm-1').setValue(true)
    wrapper.findComponent(SearchableSelect).vm.$emit('update:modelValue', 'dev-b')
    await flushPromises()

    await button(wrapper, 'Перенести').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('resolved')).toBeUndefined()
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'error', message: expect.stringContaining('сервер или систему хранения') })
    expect(wrapper.text()).toContain('Выбрано: 1')
  })
})
