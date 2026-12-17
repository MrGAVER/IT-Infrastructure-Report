import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import VMsView from '../VMsView.vue'
import { useVMsStore } from '../../stores/vms'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'
import { useInformationSystemsStore } from '../../stores/informationSystems'
import VMFormModal from '../../components/VMFormModal.vue'
import type { VirtualMachine } from '../../api/types'

function vm(i: number, overrides: Partial<VirtualMachine> = {}): VirtualMachine {
  return {
    id: `vm-${i}`,
    name: `VM-${String(i).padStart(2, '0')}`,
    operating_system_id: null,
    physical_device_id: null,
    hypervisor_os_id: null,
    purpose: null,
    description: null,
    ...overrides,
  }
}

function seed(vms: VirtualMachine[]) {
  const store = useVMsStore()
  store.all = vms
  store.total = vms.length
  store.loaded = true
  store.pageSize = 8
  useCatalogsStore().loaded = true
  useDevicesStore().loaded = true
  return store
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({ items: [], total: 0 }))),
  )
})

describe('VMsView.vue — поиск', () => {
  it('ввод запроса на странице > 1 возвращает на первую страницу, найденные ВМ видны', async () => {
    // 20 ВМ → 3 страницы по 8; искомая «VM-03» лежит на 1-й странице.
    const store = seed(Array.from({ length: 20 }, (_, i) => vm(i + 1)))
    const wrapper = mount(VMsView)
    store.setPage(3)
    await wrapper.vm.$nextTick()

    await wrapper.find('.search-box input').setValue('VM-03')

    expect(store.page).toBe(1)
    const names = wrapper.findAll('td.vmname').map((c) => c.text())
    expect(names).toEqual(['VM-03'])
    expect(wrapper.text()).not.toContain('Ничего не найдено')
  })

  it('очистка запроса тоже возвращает на первую страницу', async () => {
    const store = seed(Array.from({ length: 20 }, (_, i) => vm(i + 1)))
    const wrapper = mount(VMsView)
    await wrapper.find('.search-box input').setValue('VM-1')
    store.setPage(2)
    await wrapper.vm.$nextTick()

    await wrapper.find('.search-box input').setValue('')

    expect(store.page).toBe(1)
    expect(wrapper.findAll('td.vmname')).toHaveLength(8)
  })
})

describe('VMsView.vue — связь со списком информационных систем', () => {
  it('после сохранения ВМ список ИС помечается устаревшим: в нём показаны IP-адреса связанных ВМ', async () => {
    seed([vm(1)])
    const systems = useInformationSystemsStore()
    systems.loaded = true
    const wrapper = mount(VMsView, { global: { stubs: { VMFormModal: true } } })

    await wrapper.find('.btn-primary').trigger('click')
    wrapper.findComponent(VMFormModal).vm.$emit('saved')
    await flushPromises()

    expect(systems.loaded).toBe(false)
  })

  it('без сохранения (открыли и закрыли форму) список ИС остаётся актуальным', async () => {
    seed([vm(1)])
    const systems = useInformationSystemsStore()
    systems.loaded = true
    const wrapper = mount(VMsView, { global: { stubs: { VMFormModal: true } } })

    await wrapper.find('.btn-primary').trigger('click')
    wrapper.findComponent(VMFormModal).vm.$emit('close')
    await flushPromises()

    expect(systems.loaded).toBe(true)
  })
})

describe('VMsView.vue — отвязанные ВМ', () => {
  const rows = () => [vm(1, { physical_device_id: 'dev-1' }), vm(2), vm(3)]

  it('ВМ без хоста помечена «Не привязана», размещённая — нет', async () => {
    seed(rows())
    const wrapper = mount(VMsView)
    await flushPromises()

    const bodyRows = wrapper.findAll('tbody tr')
    expect(bodyRows[0].text()).not.toContain('Не привязана')
    expect(bodyRows[1].text()).toContain('Не привязана')
    expect(wrapper.findAll('.status.off')).toHaveLength(2)
  })

  it('галочка «Только отвязанные» оставляет в списке ВМ без хоста и показывает их число', async () => {
    const store = seed(rows())
    const wrapper = mount(VMsView)
    await flushPromises()
    expect(wrapper.find('.unbound-filter').text()).toContain('(2)')

    await wrapper.find('.unbound-filter input').setValue(true)

    expect(store.unboundOnly).toBe(true)
    expect(wrapper.findAll('tbody tr').map((r) => r.find('.vmname').text())).toEqual(['VM-02', 'VM-03'])
  })

  it('«Сбросить фильтры» снимает и фильтр отвязанных', () => {
    const store = seed(rows())
    store.unboundOnly = true
    store.search = 'x'

    store.resetFilters()

    expect(store.unboundOnly).toBe(false)
    expect(store.search).toBe('')
    expect(store.filtered).toHaveLength(3)
  })
})
