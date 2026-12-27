// Удаление вместе с вложенными данными для стеков, доменов VLAN, типов устройств, ВМ и контейнеров
// (backend/app/services/deletion_kinds.py). Устройства и ИС — в deviceDeletion.ts и informationSystemDeletion.ts.
import { api } from './client'
import type { CascadeDeletionPlan, DeviceDependentsResult, WorkloadDependentsRequest } from './types'

export type CascadeResource = 'device-stacks' | 'vlan-domains' | 'device-types' | 'vms' | 'containers'

const path = (resource: CascadeResource, id: string) => `/${resource}/${encodeURIComponent(id)}`

export function fetchCascadePlan(resource: CascadeResource, id: string): Promise<CascadeDeletionPlan> {
  return api.get<CascadeDeletionPlan>(`${path(resource, id)}/deletion-preview`)
}

export function deleteCascade(resource: CascadeResource, id: string, planToken: string): Promise<{ status: string; id: string }> {
  return api.delete<{ status: string; id: string }>(`${path(resource, id)}?plan_token=${encodeURIComponent(planToken)}`)
}

/** Перенести или отвязать то, что мешает удалить ВМ (контейнеры и ИС) или контейнер (ИС). */
export function resolveWorkloadDependents(resource: 'vms' | 'containers', id: string, payload: WorkloadDependentsRequest): Promise<DeviceDependentsResult> {
  return api.post<DeviceDependentsResult>(`${path(resource, id)}/dependents`, payload)
}
