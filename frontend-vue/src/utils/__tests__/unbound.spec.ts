import { describe, it, expect } from 'vitest'
import { isUnboundContainer, isUnboundSystem, isUnboundVM } from '../unbound'

describe('utils/unbound — те же признаки, что у правил проверки данных', () => {
  it('ВМ отвязана, когда нет физического устройства', () => {
    expect(isUnboundVM({ physical_device_id: null })).toBe(true)
    expect(isUnboundVM({ physical_device_id: 'dev-1' })).toBe(false)
  })

  it('контейнер отвязан, только если нет ни ВМ, ни устройства', () => {
    expect(isUnboundContainer({ physical_device_id: null, virtual_machine_id: null })).toBe(true)
    expect(isUnboundContainer({ physical_device_id: 'dev-1', virtual_machine_id: null })).toBe(false)
    expect(isUnboundContainer({ physical_device_id: null, virtual_machine_id: 'vm-1' })).toBe(false)
  })

  it('ИС отвязана при нуле размещений; неизвестное число (ответ на создание) отвязанным не считается', () => {
    expect(isUnboundSystem({ sources_count: 0 })).toBe(true)
    expect(isUnboundSystem({ sources_count: 2 })).toBe(false)
    expect(isUnboundSystem({})).toBe(false)
  })
})
