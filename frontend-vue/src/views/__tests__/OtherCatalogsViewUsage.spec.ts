// Столбец «Используется» на экране «Другие справочники» и окно со списком использующих записей.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import OtherCatalogsView from '../OtherCatalogsView.vue'
import CatalogUsageModal from '../../components/CatalogUsageModal.vue'
import { MODAL_TELEPORT_DISABLED } from '../../components/baseModalKeys'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'
import { useVLANsStore } from '../../stores/vlans'
import CatalogRecordFormModal from '../../components/CatalogRecordFormModal.vue'
import DeviceFormModal from '../../components/DeviceFormModal.vue'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const DEVICE = { kind: 'physical_device', kind_label: 'Физическое устройство', id: 'd-1', name: 'srv-205', target_type: 'physical_device', target_id: 'd-1' }
const MODEL = { kind: 'device_model', kind_label: 'Модель оборудования', id: 'dm-1', name: 'HP DL360', target_type: 'device-models', target_id: 'dm-1' }
const ORPHAN = { kind: 'virtual_machine', kind_label: 'Виртуальная машина', id: 'x', name: 'Запись не найдена (x)', target_type: null, target_id: null }
const RECORDS = [DEVICE]

function stubApi(overrides: Record<string, () => Response | Promise<Response>> = {}) {
  const routes: Record<string, () => Response | Promise<Response>> = {
    '/catalog-usage/device-types': () => json({ counts: { 'dt-1': 3 } }),
    '/catalog-usage/device-types/dt-1': () => json({ items: RECORDS }),
    '/catalog-usage/manufacturers': () => json({ counts: {} }),
    ...overrides,
  }
  const mock = vi.fn(async (url: string) => routes[url.slice(url.indexOf('/catalog-usage/'))]())
  vi.stubGlobal('fetch', mock)
  return mock
}

async function mountView() {
  const wrapper = mount(OtherCatalogsView, {
    global: { provide: { [MODAL_TELEPORT_DISABLED as symbol]: true }, stubs: { DeviceFormModal: true, CatalogRecordFormModal: true } },
  })
  await flushPromises()
  return wrapper
}

const usageCells = (wrapper: Awaited<ReturnType<typeof mountView>>) => wrapper.findAll('td.col-usage').map((td) => td.text())

beforeEach(() => {
  setActivePinia(createPinia())
  const catalogs = useCatalogsStore()
  catalogs.items['device-types'] = [
    { id: 'dt-1', name: 'Сервер' },
    { id: 'dt-2', name: 'Коммутатор' },
  ]
  catalogs.items['manufacturers'] = [{ id: 'mf-1', name: 'Dell' }]
  catalogs.loaded = true
  catalogs.items['device-models'] = [{ id: 'dm-1', model: 'DL360' }] as never
  const devices = useDevicesStore()
  devices.all = [{ id: 'd-1', system_name: 'srv-205' }] as never
  devices.loaded = true
  useVLANsStore().loaded = true
})

/** Открывает окно использования первой записи с заданным списком. */
async function openUsageWith(items: unknown[]) {
  const api = stubApi({ '/catalog-usage/device-types/dt-1': () => json({ items }) })
  const wrapper = await mountView()
  await wrapper.find('.usage-link').trigger('click')
  await flushPromises()
  return { api, wrapper, modal: wrapper.findComponent(CatalogUsageModal) }
}

describe('OtherCatalogsView.vue: использование записей', () => {
  it('показывает число использований; открыть список можно только у ненулевого', async () => {
    stubApi()
    const wrapper = await mountView()

    expect(usageCells(wrapper)).toEqual(['3', '0'])
    expect(wrapper.findAll('.usage-link')).toHaveLength(1)
  })

  it('по клику на число открывает окно со списком записей', async () => {
    stubApi()
    const wrapper = await mountView()

    await wrapper.find('.usage-link').trigger('click')
    await flushPromises()

    const modal = wrapper.findComponent(CatalogUsageModal)
    expect(modal.find('h2').text()).toBe('Где используется «Сервер»')
    expect(modal.find('tbody tr').text()).toContain('Физическое устройство')
    expect(modal.find('tbody tr').text()).toContain('srv-205')

    await modal.find('button[aria-label="Закрыть"]').trigger('click')
    expect(wrapper.findComponent(CatalogUsageModal).exists()).toBe(false)
  })

  it('при ошибке загрузки списка показывает сообщение и повторяет запрос по кнопке', async () => {
    let attempts = 0
    stubApi({ '/catalog-usage/device-types/dt-1': () => (++attempts === 1 ? json({ detail: 'Сбой' }, 500) : json({ items: RECORDS })) })
    const wrapper = await mountView()
    await wrapper.find('.usage-link').trigger('click')
    await flushPromises()

    const modal = wrapper.findComponent(CatalogUsageModal)
    expect(modal.find('[role="alert"]').exists()).toBe(true)
    expect(modal.find('table').exists()).toBe(false)

    await modal.find('[data-action="retry"]').trigger('click')
    await flushPromises()
    expect(modal.find('tbody tr').text()).toContain('srv-205')
  })

  it('если счётчики не загрузились, вместо числа прочерк, а не ноль', async () => {
    stubApi({ '/catalog-usage/device-types': () => json({ detail: 'Сбой' }, 500) })
    const wrapper = await mountView()

    expect(usageCells(wrapper)).toEqual(['—', '—'])
  })

  it('опоздавший ответ прежнего справочника не подменяет счётчики выбранного', async () => {
    let release!: (response: Response) => void
    stubApi({ '/catalog-usage/device-types': () => new Promise<Response>((resolve) => (release = resolve)) })
    const wrapper = await mountView()
    expect(usageCells(wrapper)).toEqual(['…', '…'])

    await wrapper
      .findAll('.catalog-item')
      .find((item) => item.text().includes('Производитель'))!
      .trigger('click')
    await flushPromises()
    release(json({ counts: { 'mf-1': 99 } }))
    await flushPromises()

    expect(usageCells(wrapper)).toEqual(['0'])
  })

  it('поиск сужает список по названию и типу и сообщает, что ничего не найдено', async () => {
    const { modal } = await openUsageWith([DEVICE, MODEL])
    const input = modal.find('input[aria-label="Поиск по списку использующих записей"]')

    await input.setValue('модель hp')
    expect(modal.findAll('tbody tr')).toHaveLength(1)
    expect(modal.find('.found-count').text()).toBe('Найдено 1 из 2')

    await input.setValue('нет такого')
    expect(modal.find('table').exists()).toBe(false)
    expect(modal.text()).toContain('ничего не найдено')
  })

  it('по названию устройства открывает его форму, а после сохранения перечитывает список и счётчики', async () => {
    const { api, wrapper, modal } = await openUsageWith([DEVICE])
    vi.spyOn(useDevicesStore(), 'reload').mockResolvedValue()

    await modal.find('.record-link').trigger('click')
    await flushPromises()
    const form = wrapper.findComponent(DeviceFormModal)
    expect(form.props('device')).toMatchObject({ id: 'd-1' })

    api.mockClear()
    form.vm.$emit('saved')
    await flushPromises()
    expect(wrapper.findComponent(DeviceFormModal).exists()).toBe(false)
    expect(api.mock.calls.map(([url]) => url.slice(url.indexOf('/catalog-usage/'))).sort()).toEqual([
      '/catalog-usage/device-types',
      '/catalog-usage/device-types/dt-1',
    ])
  })

  it.each([
    ['порта', 'device_interface', 'p-1', [], { portId: 'p-1', subinterfaceIds: [], groupId: null }],
    ['подинтерфейса', 'device_subinterface', 'p-1', ['obj-1'], { portId: 'p-1', subinterfaceIds: ['obj-1'], groupId: null }],
    ['группы портов', 'interface_group', null, ['t-1'], { portId: null, subinterfaceIds: ['t-1'], groupId: 'obj-1' }],
  ])('по названию %s открывает форму устройства и передаёт, что в ней показать', async (_title, kind, portId, subinterfaceIds, focus) => {
    const id = kind === 'device_interface' ? 'p-1' : 'obj-1'
    const record = { ...DEVICE, kind, id, name: 'srv-205 / x', target_port_id: portId, target_subinterface_ids: subinterfaceIds }
    const { wrapper, modal } = await openUsageWith([record])

    await modal.find('.record-link').trigger('click')
    await flushPromises()

    const form = wrapper.findComponent(DeviceFormModal)
    expect(form.props('device')).toMatchObject({ id: 'd-1' })
    expect(form.props('focus')).toEqual(focus)
  })

  it('по названию записи справочника открывает форму справочника', async () => {
    const { wrapper, modal } = await openUsageWith([MODEL])

    await modal.find('.record-link').trigger('click')
    await flushPromises()

    const form = wrapper.findComponent(CatalogRecordFormModal)
    expect(form.props('resource')).toBe('device-models')
    expect(form.props('item')).toMatchObject({ id: 'dm-1' })
  })

  it('запись без цели перехода показана текстом, а не ссылкой', async () => {
    const { modal } = await openUsageWith([ORPHAN])

    expect(modal.find('.record-link').exists()).toBe(false)
    expect(modal.find('tbody tr').text()).toContain('Запись не найдена')
  })
})
