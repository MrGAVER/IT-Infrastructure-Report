// Сохранение карточки стека (DeviceStackFormModal.vue): создание или обновление с проверкой версии записи.
import type { Ref } from 'vue'
import { createResource } from '../api/client'
import type { DeviceStack } from '../api/types'
import { useStaleRecordGuard } from './useStaleRecordGuard'

export interface DeviceStackSaveDeps {
  /** Редактируемый стек (null — создание). */
  stack: () => DeviceStack | null
  form: { name: string; description: string }
  readOnly: Ref<boolean>
  saving: Ref<boolean>
  errorMessage: Ref<string | null>
  onSaved: (stack: DeviceStack) => void
  close: () => void
}

export function useDeviceStackSave(deps: DeviceStackSaveDeps) {
  const staleGuard = useStaleRecordGuard({ resource: 'device-stacks', record: deps.stack, close: deps.close })

  return async function submit() {
    const { form, saving, errorMessage } = deps
    if (deps.readOnly.value) return
    errorMessage.value = null
    if (!form.name.trim()) {
      errorMessage.value = 'Укажите наименование стека.'
      return
    }
    saving.value = true
    try {
      const payload = { name: form.name.trim(), description: form.description || null }
      const stack = deps.stack()
      const saved = stack ? await staleGuard.update<DeviceStack>(stack.id, payload) : await createResource<DeviceStack>('device-stacks', payload)
      if (!saved) return
      // После создания эта же форма переходит в режим редактирования: запоминаем версию новой записи.
      staleGuard.remember(saved)
      // Родителю отдаётся сохранённая запись: DevicesView.vue после СОЗДАНИЯ переключает эту же модалку в режим редактирования,
      // чтобы добавить участников, не открывая форму заново.
      deps.onSaved(saved)
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : 'Не удалось сохранить стек устройств'
    } finally {
      saving.value = false
    }
  }
}
