// Общая логика окон удаления с предпросмотром (устройство, информационная система): загрузка плана при открытии,
// повторная загрузка после изменений и само удаление по кнопке. Разметка — components/DeletionPlanDialog.vue.
import { onMounted, ref, shallowRef } from 'vue'
import { ApiError } from '../api/client'
import { useToast } from './useToast'

interface DeletionPlanOptions<P> {
  fetchPlan: () => Promise<P>
  remove: (plan: P) => Promise<unknown>
  onRemoved: () => void
  /** Можно ли удалять по этому плану (у устройства — нет мешающих записей). По умолчанию — можно. */
  isAllowed?: (plan: P) => boolean
}

export function useDeletionPlan<P>({ fetchPlan, remove, onRemoved, isAllowed = () => true }: DeletionPlanOptions<P>) {
  const { notifyError } = useToast()
  const plan = shallowRef<P | null>(null)
  const loadError = ref('')
  const busy = ref(false)

  async function load() {
    try {
      plan.value = await fetchPlan()
      loadError.value = ''
    } catch (err) {
      plan.value = null // старый план больше не подтверждён сервером: удалять по нему нельзя
      loadError.value = err instanceof ApiError || err instanceof Error ? err.message : String(err)
    }
  }

  async function confirm() {
    if (busy.value || !plan.value || !isAllowed(plan.value)) return
    busy.value = true
    try {
      await remove(plan.value)
      onRemoved()
    } catch (err) {
      // 409 (данные изменились, запись заняли) и любые другие ошибки приходят с читаемым сообщением сервера.
      notifyError(err)
      await load() // показываем актуальный список: подтверждать нужно то, что есть сейчас
    } finally {
      busy.value = false
    }
  }

  onMounted(load)

  return { plan, loadError, busy, load, confirm }
}
