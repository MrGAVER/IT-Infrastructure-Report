import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import CascadeDeleteModal from '../CascadeDeleteModal.vue'
import type { CascadeResource } from '../../api/cascadeDeletion'
import type { CascadeDeletionPlan } from '../../api/types'

const free: CascadeDeletionPlan = { delete: [], detach: [], blockers: [], can_delete: true, token: 't1' }
const busy: CascadeDeletionPlan = {
  ...free,
  blockers: [{ key: 'containers', label: 'Контейнеры на этой ВМ', count: 1, items: ['app'], records: [{ id: 'ct-1', name: 'app' }] }],
  can_delete: false,
}

const calls: { url: string; method: string; body?: unknown }[] = []
function stubApi(plans: CascadeDeletionPlan[]) {
  calls.length = 0
  let shown = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined })
      if (url.endsWith('/deletion-preview')) return new Response(JSON.stringify(plans[Math.min(shown++, plans.length - 1)]))
      if (init?.method === 'POST') return new Response(JSON.stringify({ action: 'unbind', vms: 0, containers: 1, information_systems: 0 }))
      const items = [
        { id: 'vm-1', name: 'эта' },
        { id: 'vm-2', name: 'запасная' },
      ]
      return new Response(JSON.stringify({ items, total: 2, offset: 0, limit: 1000 }))
    }),
  )
}

async function open(resource: CascadeResource = 'vms') {
  const wrapper = mount(CascadeDeleteModal, { props: { resource, recordId: 'vm-1', recordName: 'db' } })
  await flushPromises()
  return wrapper
}
const button = (wrapper: Awaited<ReturnType<typeof open>>, text: string) => wrapper.findAll('button').find((b) => b.text() === text)!

beforeEach(() => setActivePinia(createPinia()))

describe('CascadeDeleteModal', () => {
  it('пока есть мешающие записи, удалить нельзя; после отвязки план перечитывается', async () => {
    stubApi([busy, free])
    const wrapper = await open()
    expect(button(wrapper, 'Удалить ВМ').attributes('disabled')).toBeDefined()

    await wrapper.find('input[type="checkbox"]').setValue(true)
    await button(wrapper, 'Отвязать').trigger('click')
    await flushPromises()

    const post = calls.find((c) => c.method === 'POST')!
    expect(post.url).toContain('/vms/vm-1/dependents')
    expect(post.body).toEqual({ action: 'unbind', container_ids: ['ct-1'], information_system_ids: [] })
    expect(wrapper.find('[aria-label="Мешает удалению"]').exists()).toBe(false)
    expect(button(wrapper, 'Удалить ВМ').attributes('disabled')).toBeUndefined()
  })

  it('тип устройства в использовании: объясняет, что сделать, без панели переноса', async () => {
    stubApi([busy])
    const wrapper = await open('device-types')

    expect(wrapper.text()).toContain('Сначала смените тип')
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  })
})
