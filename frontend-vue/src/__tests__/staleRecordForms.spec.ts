import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import type { Component } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import BuildingFormModal from '../components/BuildingFormModal.vue'
import CatalogRecordFormModal from '../components/CatalogRecordFormModal.vue'
import ContainerFormModal from '../components/ContainerFormModal.vue'
import DeviceStackFormModal from '../components/DeviceStackFormModal.vue'
import RackFormModal from '../components/RackFormModal.vue'
import RoomFormModal from '../components/RoomFormModal.vue'
import StructuralUnitFormModal from '../components/StructuralUnitFormModal.vue'
import VLANDomainFormModal from '../components/VLANDomainFormModal.vue'
import VLANFormModal from '../components/VLANFormModal.vue'
import { useStaleRecordConflict } from '../composables/useStaleRecordConflict'

// Форма редактирования обязана отправлять версию записи, с которой открыта: без неё сервер молча затирает чужую правку.

const UPDATED_AT = '2026-12-01T10:00:00.000Z'
const record = { id: 'x-1', name: 'Запись', updated_at: UPDATED_AT }

const FORMS: Array<[resource: string, component: Component, props: Record<string, unknown>]> = [
  ['buildings', BuildingFormModal, { building: record }],
  ['rooms', RoomFormModal, { room: record, buildingId: 'b-1' }],
  ['racks', RackFormModal, { rack: record, roomId: 'r-1' }],
  ['structural-units', StructuralUnitFormModal, { unit: record, defaultParentId: null }],
  ['vlans', VLANFormModal, { definition: { ...record, vlan_id: 10 } }],
  ['vlan-domains', VLANDomainFormModal, { domain: record }],
  ['device-stacks', DeviceStackFormModal, { stack: record }],
  ['containers', ContainerFormModal, { container: record }],
  ['manufacturers', CatalogRecordFormModal, { resource: 'manufacturers', item: record }],
]

let puts: Array<{ url: string; body: Record<string, unknown> }> = []
let putStatus = 200

function fakeFetch(url: string, init?: RequestInit) {
  if (init?.method === 'PUT') {
    puts.push({ url, body: JSON.parse(String(init.body)) })
    const body = putStatus === 200 ? record : { detail: { code: 'STALE_RECORD', message: 'Запись изменена' } }
    return Promise.resolve(new Response(JSON.stringify(body), { status: putStatus }))
  }
  return Promise.resolve(new Response(JSON.stringify({ items: [], members: [], connections: [], total: 0, offset: 0, limit: 1000 })))
}

async function save(component: Component, props: Record<string, unknown>) {
  const wrapper = mount(component, { props })
  await flushPromises()
  // Часть окон рендерится через Teleport в <body> (BaseModal) — тогда формы нет внутри обёртки компонента.
  const form = wrapper.find('form').exists() ? wrapper.find('form') : new DOMWrapper(document.body).find('form')
  await form.trigger('submit')
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  setActivePinia(createPinia())
  document.body.innerHTML = ''
  useStaleRecordConflict().resolve('stay')
  vi.stubGlobal('fetch', vi.fn(fakeFetch))
  puts = []
  putStatus = 200
})

describe.each(FORMS)('форма %s', (resource, component, props) => {
  it('отправляет версию записи', async () => {
    const wrapper = await save(component, props)

    expect(puts).toHaveLength(1)
    expect(puts[0].url).toContain(`/resources/${resource}/x-1`)
    expect(puts[0].body.expected_updated_at).toBe(UPDATED_AT)
    expect(wrapper.emitted('saved')).toHaveLength(1)
  })

  it('при конфликте и отказе перезаписать не сообщает о сохранении', async () => {
    putStatus = 409
    const wrapper = await save(component, props)

    useStaleRecordConflict().resolve('stay')
    await flushPromises()

    expect(puts).toHaveLength(1)
    expect(wrapper.emitted('saved')).toBeUndefined()
  })
})

// updateResource с версией из снимка формы — только в guard; точечные записи по явному действию пользователя — patchResource, который
// сам читает версию перед записью. Новая форма, вызвавшая одно из них напрямую, уронит этот тест.
const DIRECT_CALLS = {
  updateResource: ['api/client.ts', 'composables/useStaleRecordGuard.ts'],
  patchResource: ['api/client.ts', 'composables/useDeviceDomains.ts', 'composables/useNeighborSync.ts', 'composables/useStaleRecordGuard.ts'],
}

const SRC = join(__dirname, '..')

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === '__tests__' ? [] : sourceFiles(path)
    return /\.(ts|vue)$/.test(name) && !name.endsWith('.spec.ts') ? [path] : []
  })
}

describe('страж: формы обновляют записи только через useStaleRecordGuard', () => {
  it.each(Object.entries(DIRECT_CALLS))('прямой вызов %s есть только в перечисленных файлах', (name, allowed) => {
    const call = new RegExp(`\\b${name}\\s*[<(]`)
    const direct = sourceFiles(SRC)
      .filter((path) => call.test(readFileSync(path, 'utf-8')))
      .map((path) => relative(SRC, path).split('\\').join('/'))

    expect(direct.sort()).toEqual(allowed)
  })
})
