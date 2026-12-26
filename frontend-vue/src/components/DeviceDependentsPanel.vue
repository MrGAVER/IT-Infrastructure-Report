<script setup lang="ts">
// Мешающие удалению устройства записи — ВМ, контейнеры и размещения ИС (DeviceDeleteModal.vue). Они самостоятельные: удалить их вместе с
// устройством нельзя, но можно перенести на другое устройство или отвязать. Отвязанная запись остаётся в реестре и попадает в проверку
// данных («Готовность отчёта») и в списки ВМ, контейнеров и ИС с пометкой «Не привязана». Сам выбор — в DependentsPanel.vue.
import { onMounted } from 'vue'
import { resolveDeviceDependents } from '../api/deviceDeletion'
import type { DeletionPlanEntry } from '../api/types'
import { useCatalogsStore } from '../stores/catalogs'
import { useDevicesStore } from '../stores/devices'
import { filterHostDevices } from '../utils/deviceFilters'
import { sortOptionsByLabel } from '../utils/selectOptions'
import DependentsPanel from './DependentsPanel.vue'

const props = defineProps<{ deviceId: string; entries: DeletionPlanEntry[] }>()
const emit = defineEmits<{ resolved: [] }>()

const devices = useDevicesStore()
const catalogs = useCatalogsStore()

onMounted(() => {
  void devices.ensureLoaded()
  void catalogs.ensureLoaded()
})

/** Если среди выбранного есть ВМ, переносить можно только на сервер или систему хранения (то же правило, что в форме ВМ). */
function targets(keys: Set<string>) {
  const candidates = keys.has('vms') ? filterHostDevices(devices.all, catalogs) : devices.all
  return sortOptionsByLabel(candidates.filter((d) => d.id !== props.deviceId).map((d) => ({ value: d.id, label: d.system_name || d.serial_number })))
}

async function resolve(action: 'move' | 'unbind', targetId: string, ids: Record<string, string[]>) {
  const done = await resolveDeviceDependents(props.deviceId, {
    action,
    ...(action === 'move' ? { target_device_id: targetId } : {}),
    vm_ids: ids.vms ?? [],
    container_ids: ids.containers ?? [],
    information_system_ids: ids.is_sources ?? [],
  })
  return done.vms + done.containers + done.information_systems
}
</script>

<template>
  <DependentsPanel
    :entries="entries"
    :targets="targets"
    target-placeholder="Перенести на устройство…"
    hint="Отвязанные записи останутся в реестре без устройства и будут отмечены в проверке данных."
    :resolve="resolve"
    @resolved="emit('resolved')"
  />
</template>
