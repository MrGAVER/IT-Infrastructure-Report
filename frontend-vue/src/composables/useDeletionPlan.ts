// Общая логика окон удаления с предпросмотром (устройство, информационная система): загрузка плана при открытии,
// повторная загрузка после изменений и само удаление по кнопке. Разметка — components/DeletionPlanDialog.vue.
import { onMounted, ref, shallowRef } from 'vue'
import { ApiError } from '../api/client'
import { useToast } from './useToast'

interface DeletionPlanOptions<P> {
  fetchPlan: () => Promise<P>
  remove: () => Promise<unknown>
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
      loadError.value = err instanceof ApiError || err instanceof Error ? err.message : String(err)
    }
  }

  async function confirm() {
    if (busy.value || !plan.value || !isAllowed(plan.value)) return
    busy.value = true
    try {
      await remove()
      onRemoved()
    } catch (err) {
      // 409 (запись заняли, пока окно было открыто) и любые другие ошибки приходят с читаемым сообщением сервера.
      notifyError(err)
    } finally {
      busy.value = false
    }
  }

  onMounted(load)

  return { plan, loadError, busy, load, confirm }
}
