import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reloadDeviceDependents } from '../reloadDeviceDependents'
import { useConnectionsStore } from '../../stores/connections'
import { useDeviceStacksStore } from '../../stores/deviceStacks'
import { useVLANDomainsStore } from '../../stores/vlanDomains'
import { useVLANsStore } from '../../stores/vlans'
import { useCatalogsStore } from '../../stores/catalogs'

beforeEach(() => setActivePinia(createPinia()))

function spyReloads() {
  return {
    connections: vi.spyOn(useConnectionsStore(), 'reload').mockResolvedValue(),
    stacks: vi.spyOn(useDeviceStacksStore(), 'reload').mockResolvedValue(),
    domains: vi.spyOn(useVLANDomainsStore(), 'reload').mockResolvedValue(),
    vlans: vi.spyOn(useVLANsStore(), 'reload').mockResolvedValue(),
    catalogs: vi.spyOn(useCatalogsStore(), 'reload').mockResolvedValue(),
  }
}

describe('reloadDeviceDependents', () => {
  it('перечитывает только уже загруженные сторы', async () => {
    const spies = spyReloads()
    useConnectionsStore().loaded = true
    useDeviceStacksStore().loaded = true

    await reloadDeviceDependents()

    expect(spies.connections).toHaveBeenCalledTimes(1)
    expect(spies.stacks).toHaveBeenCalledTimes(1)
    expect(spies.domains).not.toHaveBeenCalled()
    expect(spies.vlans).not.toHaveBeenCalled()
    expect(spies.catalogs).not.toHaveBeenCalled()
  })

  it('ошибка одного стора не мешает остальным и не пробрасывается', async () => {
    const spies = spyReloads()
    for (const store of [useConnectionsStore(), useDeviceStacksStore(), useVLANDomainsStore()]) store.loaded = true
    spies.connections.mockRejectedValue(new Error('сеть'))

    await expect(reloadDeviceDependents()).resolves.toBeUndefined()

    expect(spies.stacks).toHaveBeenCalledTimes(1)
    expect(spies.domains).toHaveBeenCalledTimes(1)
  })
})
