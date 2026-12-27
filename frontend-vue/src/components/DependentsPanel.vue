<script setup lang="ts">
// Мешающие удалению самостоятельные записи: выбрать сразу группу и перенести её в другое место или отвязать. Используется окнами
// удаления устройства (DeviceDependentsPanel.vue), ВМ и контейнера (CascadeDeleteModal.vue) — они задают, куда переносить и каким запросом.
import { computed, ref } from 'vue'
import type { DeletionPlanEntry } from '../api/types'
import { useToast } from '../composables/useToast'
import SearchableSelect from './SearchableSelect.vue'

const props = defineProps<{
  entries: DeletionPlanEntry[]
  /** Куда можно перенести выбранное; keys — ключи групп, в которых что-то выбрано. */
  targets: (keys: Set<string>) => { value: string; label: string }[]
  targetPlaceholder: string
  hint: string
  /** Выполняет перенос или отвязку и возвращает число записей; ids — выбранное по ключам групп. */
  resolve: (action: 'move' | 'unbind', targetId: string, ids: Record<string, string[]>) => Promise<number>
}>()
const emit = defineEmits<{ resolved: [] }>()

const { notify, notifyError } = useToast()

const selected = ref<Set<string>>(new Set())
const targetId = ref('')
const busy = ref(false)

const recordsOf = (entry: DeletionPlanEntry) => entry.records ?? []
const selectedIds = computed<Record<string, string[]>>(() =>
  Object.fromEntries(
    props.entries.map((entry) => [
      entry.key,
      recordsOf(entry)
        .filter((r) => selected.value.has(r.id))
        .map((r) => r.id),
    ]),
  ),
)
const selectedCount = computed(() => Object.values(selectedIds.value).reduce((sum, ids) => sum + ids.length, 0))
const targetOptions = computed(() => props.targets(new Set(Object.keys(selectedIds.value).filter((key) => selectedIds.value[key].length))))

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

async function run(action: 'move' | 'unbind') {
  if (busy.value || !selectedCount.value || (action === 'move' && !targetId.value)) return
  busy.value = true
  try {
    const total = await props.resolve(action, targetId.value, selectedIds.value)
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
        <SearchableSelect v-model="targetId" :options="targetOptions" :placeholder="targetPlaceholder" :disabled="busy || !selectedCount" />
      </div>
      <button type="button" class="btn btn-secondary" :disabled="busy || !selectedCount || !targetId" @click="run('move')">Перенести</button>
      <button type="button" class="btn btn-secondary" :disabled="busy || !selectedCount" @click="run('unbind')">Отвязать</button>
    </div>
    <p class="hint">{{ hint }}</p>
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
