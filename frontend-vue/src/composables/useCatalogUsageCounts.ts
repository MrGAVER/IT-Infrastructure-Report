// Счётчики использования записей выбранного справочника: перезагружаются при смене справочника и по reload().
import { ref, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { fetchCatalogUsageCounts } from '../api/catalogUsage'
import { useToast } from './useToast'

export function useCatalogUsageCounts(resource: MaybeRefOrGetter<string>) {
  const { notifyError } = useToast()
  /** null — счётчики ещё не загружены (или не загрузились, см. failed). */
  const counts = ref<Record<string, number> | null>(null)
  const failed = ref(false)
  // Номер последнего запроса: ответ на прежний справочник, пришедший позже, отбрасывается.
  let latest = 0

  async function reload() {
    const request = ++latest
    failed.value = false
    try {
      const loaded = await fetchCatalogUsageCounts(toValue(resource))
      if (request === latest) counts.value = loaded
    } catch (err) {
      if (request !== latest) return
      counts.value = null
      failed.value = true
      notifyError(err)
    }
  }

  watch(
    () => toValue(resource),
    () => {
      counts.value = null
      void reload()
    },
    { immediate: true },
  )

  return { counts, failed, reload }
}
