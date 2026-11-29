// Воспроизведение C-6 (ветка integration/single-instance-lock-and-ui-fixes-2026-11-28).
// Положить в frontend-vue/src/composables/__tests__/ и запустить: npx vitest run src/composables/__tests__/useFindingEditor.repro-c6.spec.ts
// Тесты КРАСНЫЕ на текущем коде: ensureLoaded() стора при сбое загрузки не бросает исключение (ошибка уходит в state.error), поэтому
// useFindingEditor.open() не отличает «загрузили» от «не загрузили» и открывает форму с пустыми справочниками.
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { createLatestRequest } from '../../utils/latestRequest'
import { useFindingEditor } from '../useFindingEditor'
import { useToast } from '../useToast'
import { useCatalogsStore } from '../../stores/catalogs'
import { useDevicesStore } from '../../stores/devices'
import { useVLANsStore } from '../../stores/vlans'

beforeEach(() => {
  setActivePinia(createPinia())
  useToast().toasts.splice(0)
})

describe('C-6: сбой загрузки связанного справочника при открытии окна редактирования', () => {
  it('ensure() по сбою загрузки возвращается нормально, а данные не загружены (факт текущего контракта)', async () => {
    const latest = createLatestRequest()
    const state = reactive({ loaded: false, loading: false, error: null as string | null })
    const load = () =>
      latest.run(state, {
        fetch: async () => {
          throw new Error('500')
        },
        apply: () => {
          state.loaded = true
        },
        errorMessage: 'не удалось загрузить',
      })

    await expect(latest.ensure(state, load)).resolves.toBeUndefined()
    expect(state.loaded).toBe(false)
    expect(state.error).toBe('500')
  })

  it('справочники не загрузились — форма не открывается, пользователь видит причину', async () => {
    const devices = useDevicesStore()
    devices.all = [{ id: 'dev-1', system_name: 'srv-1' }] as never
    devices.loaded = true
    const catalogs = useCatalogsStore()
    // ровно то, что делает настоящий ensureLoaded() при сбое сети: возвращается без исключения, loaded остаётся false, error заполнен
    vi.spyOn(catalogs, 'ensureLoaded').mockImplementation(async () => {
      catalogs.error = 'Не удалось загрузить справочники'
    })
    vi.spyOn(useVLANsStore(), 'ensureLoaded').mockResolvedValue(undefined as never)
    const editor = useFindingEditor(vi.fn())

    await editor.open({ type: 'physical_device', id: 'dev-1', name: 'srv-1' })

    expect(editor.device.value, 'форма открыта с пустыми списками').toBeNull()
    expect(useToast().toasts.some((toast) => toast.type === 'error')).toBe(true)
  })
  it('сбой самого списка — своё сообщение с причиной, а не «объект не найден», и форма не открывается', async () => {
    const devices = useDevicesStore()
    vi.spyOn(devices, 'ensureLoaded').mockImplementation(async () => {
      devices.error = 'Сервер недоступен'
    })
    const catalogs = useCatalogsStore()
    catalogs.loaded = true
    vi.spyOn(useVLANsStore(), 'ensureLoaded').mockResolvedValue(undefined as never)
    const editor = useFindingEditor(vi.fn())

    await editor.open({ type: 'physical_device', id: 'dev-1', name: 'srv-1' })

    expect(editor.device.value).toBeNull()
    const messages = useToast().toasts.map((toast) => toast.message)
    expect(messages.some((text) => text.includes('Сервер недоступен') && text.includes('srv-1'))).toBe(true)
    expect(messages.some((text) => text.includes('не найден'))).toBe(false)
  })

  it('сбой справочника и сбой списка дают разные сообщения', async () => {
    const devices = useDevicesStore()
    devices.all = [{ id: 'dev-1', system_name: 'srv-1' }] as never
    devices.loaded = true
    const catalogs = useCatalogsStore()
    vi.spyOn(catalogs, 'ensureLoaded').mockImplementation(async () => {
      catalogs.error = 'Не удалось загрузить справочники'
    })
    vi.spyOn(useVLANsStore(), 'ensureLoaded').mockResolvedValue(undefined as never)
    await useFindingEditor(vi.fn()).open({ type: 'physical_device', id: 'dev-1', name: 'srv-1' })

    expect(useToast().toasts.map((toast) => toast.message)).toEqual([expect.stringContaining('данные для формы')])
  })
})
