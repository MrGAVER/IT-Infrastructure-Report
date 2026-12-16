// Удаление физического устройства вместе с вложенными данными: предпросмотр и само удаление
// (backend/app/api/devices.py, backend/app/services/device_deletion.py). Общий DELETE /resources/devices/{id} не используется:
// он отказывает, пока на устройство что-то ссылается (порты, VLAN, группы).
import { api } from './client'
import type { DeviceDeletionPlan } from './types'

/** Что удалится, что отвяжется и что мешает удалению (только чтение). */
export function fetchDeviceDeletionPlan(deviceId: string): Promise<DeviceDeletionPlan> {
  return api.get<DeviceDeletionPlan>(`/devices/${encodeURIComponent(deviceId)}/deletion-preview`)
}

/** Удаляет устройство и всё вложенное одной транзакцией; 409, если его занимают ВМ, контейнеры или информационные системы. */
export function deleteDeviceWithNested(deviceId: string): Promise<{ status: string; id: string }> {
  return api.delete<{ status: string; id: string }>(`/devices/${encodeURIComponent(deviceId)}`)
}
