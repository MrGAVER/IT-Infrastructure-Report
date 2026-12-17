<script setup lang="ts">
// Мешающие удалению устройства записи — ВМ, контейнеры и размещения ИС (DeviceDeleteModal.vue). Они самостоятельные: удалить их вместе с
// устройством нельзя, но можно выбрать сразу группу и перенести её на другое устройство или отвязать. Отвязанная запись остаётся в
// реестре и попадает в проверку данных («Готовность отчёта») и в списки ВМ, контейнеров и ИС с пометкой «Не привязана».
import { computed, onMounted, ref } from 'vue'
import { resolveDeviceDependents } from '../api/deviceDeletion'
import type { DeletionPlanEntry, DeviceDependentsRequest } from '../api/types'
import { useCatalogsStore } from '../stores/catalogs'
import { useDevicesStore } from '../stores/devices'
import { useToast } from '../composables/useToast'
import { filterHostDevices } from '../utils/deviceFilters'
import { sortOptionsByLabel } from '../utils/selectOptions'
import SearchableSelect from './SearchableSelect.vue'

const props = defineProps<{ deviceId: string; entries: DeletionPlanEntry[] }>()
const emit = defineEmits<{ resolved: [] }>()

const devices = useDevicesStore()
const catalogs = useCatalogsStore()
const { notify, notifyError } = useToast()

const selected = ref<Set<string>>(new Set())
const targetId = ref('')
const busy = ref(false)

onMounted(() => {
  void devices.ensureLoaded()
  void catalogs.ensureLoaded()
})

const recordsOf = (entry: DeletionPlanEntry) => entry.records ?? []
const selectedOf = (key: string) =>
  props.entries
    .filter((e) => e.key === key)
    .flatMap(recordsOf)
    .filter((r) => selected.value.has(r.id))
const selectedCount = computed(() => props.entries.reduce((sum, entry) => sum + recordsOf(entry).filter((r) => selected.value.has(r.id)).length, 0))

function toggle(id: string) {
  const next = new Set(selected.value)
  if (!next.delete(id)) next.add(id)
  selected.value = next
}
function allSelected(entry: DeletionPlanEntry): boolean {
  const records = recordsOf(entry)
  return records.length > 0 && records.every((r) => selected.value.has(r.id))
}
function toggleAll(entry: DeletionPlanEntry) {
  const next = new Set(selected.value)
  const everything = allSelected(entry)
  for (const r of recordsOf(entry)) {
    if (everything) next.delete(r.id)
    else next.add(r.id)
  }
  selected.value = next
}

/** Если среди выбранного есть ВМ, переносить можно только на сервер или систему хранения (то же правило, что в форме ВМ). */
const targetOptions = computed(() => {
  const withVms = selectedOf('vms').length > 0
  const candidates = withVms ? filterHostDevices(devices.all, catalogs) : devices.all
  return sortOptionsByLabel(candidates.filter((d) => d.id !== props.deviceId).map((d) => ({ value: d.id, label: d.system_name || d.serial_number })))
})

function request(action: 'move' | 'unbind'): DeviceDependentsRequest {
  return {
    action,
    ...(action === 'move' ? { target_device_id: targetId.value } : {}),
    vm_ids: selectedOf('vms').map((r) => r.id),
    container_ids: selectedOf('containers').map((r) => r.id),
    information_system_ids: selectedOf('is_sources').map((r) => r.id),
  }
}

async function run(action: 'move' | 'unbind') {
  if (busy.value || !selectedCount.value || (action === 'move' && !targetId.value)) return
  busy.value = true
  try {
    const done = await resolveDeviceDependents(props.deviceId, request(action))
    const total = done.vms + done.containers + done.information_systems
    notify(action === 'move' ? `Перенесено записей: ${total}` : `Отвязано записей: ${total}`, 'success')
    selected.value = new Set()
    targetId.value = ''
    emit('resolved')
  } catch (err) {
    notifyError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="dependents">
    <section v-for="entry in entries" :key="entry.key" class="group" :aria-label="entry.label">
      <label class="group-head">
        <input type="checkbox" :checked="allSelected(entry)" :aria-label="`Выбрать все: ${entry.label}`" @change="toggleAll(entry)" />
        <strong>{{ entry.label }}: {{ entry.count }}</strong>
      </label>
      <ul>
        <li v-for="record in recordsOf(entry)" :key="record.id">
          <label>
            <input type="checkbox" :checked="selected.has(record.id)" @change="toggle(record.id)" />
            <span>{{ record.name }}</span>
          </label>
        </li>
      </ul>
    </section>

    <div class="bar">
      <span class="chosen">Выбрано: {{ selectedCount }}</span>
      <div class="target">
        <SearchableSelect v-model="targetId" :options="targetOptions" placeholder="Перенести на устройство…" :disabled="busy || !selectedCount" />
      </div>
      <button type="button" class="btn btn-secondary" :disabled="busy || !selectedCount || !targetId" @click="run('move')">Перенести</button>
      <button type="button" class="btn btn-secondary" :disabled="busy || !selectedCount" @click="run('unbind')">Отвязать</button>
    </div>
    <p class="hint">Отвязанные записи останутся в реестре без устройства и будут отмечены в проверке данных.</p>
  </div>
</template>

<style scoped>
.group {
  margin-bottom: 8px;
}
.group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  cursor: pointer;
}
ul {
  margin: 4px 0 0;
  padding-left: 22px;
  list-style: none;
  max-height: 22vh;
  overflow-y: auto;
  font-size: 12.5px;
}
li label {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}
.chosen {
  font-size: 12px;
  color: var(--ink-muted);
}
.target {
  flex: 1 1 200px;
  min-width: 180px;
}
.hint {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}
</style>
