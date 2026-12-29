// Использование записей справочников (backend/app/services/catalog_usage.py).
import { api } from './client'
import type { CatalogUsageRecord } from './types'

const path = (resource: string) => `/catalog-usage/${encodeURIComponent(resource)}`

/** id записи справочника → число использующих объектов; записей без использований в ответе нет. */
export async function fetchCatalogUsageCounts(resource: string): Promise<Record<string, number>> {
  const { counts } = await api.get<{ counts?: Record<string, number> }>(path(resource))
  // Без counts столбец показал бы нули там, где данных просто нет, — это ошибка, а не «не используется».
  if (!counts) throw new Error('Сервер не вернул данные об использовании записей')
  return counts
}

export async function fetchCatalogUsage(resource: string, itemId: string): Promise<CatalogUsageRecord[]> {
  return (await api.get<{ items: CatalogUsageRecord[] }>(`${path(resource)}/${encodeURIComponent(itemId)}`)).items
}
