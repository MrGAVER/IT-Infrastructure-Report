// Столбец «Используется» на экране «Другие справочники» и окно со списком использующих записей.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import OtherCatalogsView from '../OtherCatalogsView.vue'
import CatalogUsageModal from '../../components/CatalogUsageModal.vue'
import { MODAL_TELEPORT_DISABLED } from '../../components/baseModalKeys'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const RECORDS = [{ kind: 'physical_device', kind_label: 'Физическое устройство', id: 'd-1', name: 'srv-205' }]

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
  const wrapper = mount(OtherCatalogsView, { global: { provide: { [MODAL_TELEPORT_DISABLED as symbol]: true } } })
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
  useDevicesStore().loaded = true
})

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
})
