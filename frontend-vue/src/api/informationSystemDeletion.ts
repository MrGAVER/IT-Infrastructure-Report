// Удаление информационной системы вместе с вложенными данными: предпросмотр и само удаление
// (backend/app/services/information_system_deletion.py). Общий DELETE /resources/information-systems/{id} не используется:
// он отказывает, пока у ИС есть подразделения, протоколы или размещения.
import { api } from './client'
import type { InformationSystemDeletionPlan } from './types'

const path = (systemId: string) => `/information-systems/${encodeURIComponent(systemId)}`

/** Что удалится вместе с ИС и что останется в реестре без связи с ней (только чтение). */
export function fetchInformationSystemDeletionPlan(systemId: string): Promise<InformationSystemDeletionPlan> {
  return api.get<InformationSystemDeletionPlan>(`${path(systemId)}/deletion-preview`)
}

/** Удаляет ИС и всё вложенное одной транзакцией; 409, если данные изменились после предпросмотра. */
export function deleteInformationSystemWithNested(systemId: string, planToken: string): Promise<{ status: string; id: string }> {
  return api.delete<{ status: string; id: string }>(`${path(systemId)}?plan_token=${encodeURIComponent(planToken)}`)
}
