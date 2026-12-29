// Физические устройства и сводка дашборда. Часть типов API, см. ./index.ts.

/** GET /api/v1/devices — сырые поля PhysicalDevice + обогащение из enrich_devices(). */
export interface Device {
  id: string
  device_type_id: string
  manufacturer_id: string | null
  model_id: string | null
  serial_number: string
  system_name: string | null
  operating_system_id: string | null
  embedded_os_id: string | null
  siem_enabled: boolean
  building_id: string | null
  room_id: string | null
  rack_id: string | null
  rack_position: string | null
  description: string | null
  diagram_icon_id: string | null
  // Необязательный блок "Сертификат ОАЦ" — см. models.PhysicalDevice в backend/app/models/.
  oac_certificate_number: string | null
  oac_certificate_registry_date: string | null
  created_at?: string
  updated_at?: string
  // enrich_devices()
  management_interface: string
  management_ips: string
  interface_count: number
  embedded_os_name: string
  embedded_os_version: string
  vlan_summary: string
  // Принадлежность к стеку устройств (DeviceStackMember) — см. models/. Устройство состоит
  // максимум в одном стеке, все три поля либо все null (вне стека), либо все заполнены разом.
  stack_id: string | null
  stack_name: string | null
  stack_position: number | null
}

export interface DevicesResponse {
  items: Device[]
  total: number
}

export interface DashboardCounts {
  information_systems: number
  physical_devices: number
  virtual_machines: number
  containers: number
  connections: number
  vlan: number
  software: number
}

/** Запись, которая мешает удалению устройства: по id окно удаления переносит или отвязывает выбранные. */
export interface DeletionPlanRecord {
  id: string
  name: string
}

/** Строка предпросмотра удаления: что это (label), сколько (count) и первые названия (items; остальные — только в count). */
export interface DeletionPlanEntry {
  key: string
  label: string
  count: number
  items: string[]
  /** Только у мешающих записей (blockers): все записи целиком, items обрезан. */
  records?: DeletionPlanRecord[]
}

/** POST /api/v1/devices/{id}/dependents: перенести (move, нужен target_device_id) или отвязать (unbind) ВМ, контейнеры и размещения ИС. */
export interface DeviceDependentsRequest {
  action: 'move' | 'unbind'
  target_device_id?: string
  vm_ids: string[]
  container_ids: string[]
  information_system_ids: string[]
}

export interface DeviceDependentsResult {
  action: 'move' | 'unbind'
  vms: number
  containers: number
  information_systems: number
}

/** GET /api/v1/devices/{id}/deletion-preview (backend/app/services/device_deletion.py): что произойдёт при удалении устройства. */
export interface DeviceDeletionPlan {
  device: { id: string; label: string; serial_number: string }
  /** Удалится вместе с устройством. */
  delete: DeletionPlanEntry[]
  /** Останется, но потеряет ссылку на устройство. */
  detach: DeletionPlanEntry[]
  /** Мешает удалению: ВМ, контейнеры, размещение ИС. */
  blockers: DeletionPlanEntry[]
  can_delete: boolean
  /** Отпечаток удаляемого: передаётся в DELETE, чтобы не удалить изменившееся после предпросмотра. */
  token: string
}

/** GET /api/v1/{вид}/{id}/deletion-preview для стеков, доменов VLAN, типов устройств, ВМ и контейнеров. */
export interface CascadeDeletionPlan {
  delete: DeletionPlanEntry[]
  detach: DeletionPlanEntry[]
  blockers: DeletionPlanEntry[]
  can_delete: boolean
  token: string
}

/** POST /api/v1/vms/{id}/dependents и /containers/{id}/dependents. target_id нужен только при move. */
export interface WorkloadDependentsRequest {
  action: 'move' | 'unbind'
  target_id?: string
  container_ids: string[]
  information_system_ids: string[]
}

/** Что показать в форме устройства при переходе к нему из другого экрана: порт, его подинтерфейс или группу портов. */
export interface DeviceFocus {
  portId?: string | null
  subinterfaceIds?: readonly string[]
  groupId?: string | null
}
