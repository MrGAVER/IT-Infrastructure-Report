import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InformationSystemDeleteModal from '../InformationSystemDeleteModal.vue'
import { useToast } from '../../composables/useToast'
import type { InformationSystem, InformationSystemDeletionPlan } from '../../api/types'

const system = { id: 'is-1', name: 'СЭД' } as InformationSystem

const fullPlan: InformationSystemDeletionPlan = {
  system: { id: 'is-1', name: 'СЭД' },
  delete: [{ key: 'sources', label: 'Размещения и источники данных', count: 12, items: ['ВМ «vm-sed»', 'Вручную: Шлюз'] }],
  detach: [{ key: 'vms', label: 'Виртуальные машины', count: 1, items: ['vm-sed'] }],
  token: 'abc123',
}

const calls: { url: string; method: string }[] = []
function stubApi(plan: InformationSystemDeletionPlan | null, deleteStatus = 200) {
  calls.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? 'GET' })
      if (init?.method === 'DELETE') {
        const body = deleteStatus === 200 ? { status: 'deleted', id: 'is-1' } : { detail: { code: 'INTEGRITY_ERROR', message: 'Не удалось удалить' } }
        return new Response(JSON.stringify(body), { status: deleteStatus })
      }
      if (!plan) return new Response(JSON.stringify({ detail: 'Информационная система не найдена' }), { status: 404 })
      return new Response(JSON.stringify(plan))
    }),
  )
}

async function open() {
  const wrapper = mount(InformationSystemDeleteModal, { props: { system } })
  await flushPromises()
  return wrapper
}
const button = (wrapper: Awaited<ReturnType<typeof open>>, text: string) => wrapper.findAll('button').find((b) => b.text() === text)!

beforeEach(() => {
  setActivePinia(createPinia())
  useToast().toasts.length = 0
})

describe('InformationSystemDeleteModal', () => {
  it('показывает, что будет удалено и что останется, с количеством и названиями', async () => {
    stubApi(fullPlan)
    const wrapper = await open()

    expect(wrapper.find('h2').text()).toBe('Удалить информационную систему «СЭД»?')
    expect(wrapper.find('[aria-label="Будет удалено"]').text()).toContain('Размещения и источники данных: 12')
    expect(wrapper.text()).toContain('ВМ «vm-sed», Вручную: Шлюз и ещё 10')
    expect(wrapper.find('[aria-label="Будет отвязано"]').text()).toContain('Виртуальные машины: 1')
    expect(calls).toEqual([{ url: expect.stringContaining('/information-systems/is-1/deletion-preview'), method: 'GET' }])
  })

  it('пустая ИС: объясняет, что удалится только запись, раздела «останется» нет', async () => {
    stubApi({ ...fullPlan, delete: [], detach: [] })
    const wrapper = await open()

    expect(wrapper.text()).toContain('Вложенных данных нет')
    expect(wrapper.find('[aria-label="Будет отвязано"]').exists()).toBe(false)
    expect(button(wrapper, 'Удалить ИС').attributes('disabled')).toBeUndefined()
  })

  it('пока предпросмотр не загружен или не получен, удалить нельзя', async () => {
    stubApi(null)
    const wrapper = mount(InformationSystemDeleteModal, { props: { system } })
    expect(button(wrapper, 'Удалить ИС').attributes('disabled')).toBeDefined()

    await flushPromises()

    expect(wrapper.find('[role="alert"]').text()).toContain('Информационная система не найдена')
    expect(button(wrapper, 'Удалить ИС').attributes('disabled')).toBeDefined()
  })

  it('подтверждение: DELETE /information-systems/{id} и событие deleted', async () => {
    stubApi(fullPlan)
    const wrapper = await open()

    await button(wrapper, 'Удалить ИС').trigger('click')
    await flushPromises()

    const del = calls.find((c) => c.method === 'DELETE')!
    expect(del.url).toMatch(/\/information-systems\/is-1\?plan_token=abc123$/)
    expect(del.url).not.toContain('/resources/')
    expect(wrapper.emitted('deleted')).toEqual([[system]])
  })

  it('отказ сервера: окно остаётся открытым, сообщение в уведомлении, список перечитывается', async () => {
    stubApi(fullPlan, 409)
    const wrapper = await open()

    await button(wrapper, 'Удалить ИС').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('deleted')).toBeUndefined()
    expect(useToast().toasts.at(-1)).toMatchObject({ type: 'error', message: 'Не удалось удалить' })
    expect(calls.map((c) => c.method)).toEqual(['GET', 'DELETE', 'GET'])
    expect(button(wrapper, 'Удалить ИС').attributes('disabled')).toBeUndefined()
  })
})
