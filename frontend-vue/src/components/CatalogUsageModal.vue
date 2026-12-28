<script setup lang="ts">
// Окно «где используется запись справочника»: открывается по числу в столбце «Используется» (OtherCatalogsView.vue).
import { computed, onMounted, ref, useId, watch } from 'vue'
import { fetchCatalogUsage } from '../api/catalogUsage'
import { isEditableEntity } from '../api/consistency'
import type { CatalogUsageRecord, DeviceFocus } from '../api/types'
import { useFindingEditor } from '../composables/useFindingEditor'
import { usePagedList } from '../composables/usePagedList'
import { useToast } from '../composables/useToast'
import { vTruncateTooltip } from '../directives/truncateTooltip'
import { useCatalogsStore } from '../stores/catalogs'
import { filterBySearch } from '../utils/textSearch'
import BaseModal from './BaseModal.vue'
import CatalogRecordFormModal from './CatalogRecordFormModal.vue'
import EntityEditorModals from './EntityEditorModals.vue'
import PagedListFooter from './PagedListFooter.vue'
import ScrollableTableWrap from './ScrollableTableWrap.vue'
import '../styles/list-toolbar.css'

const props = defineProps<{
  resource: string
  itemId: string
  /** Название записи справочника для заголовка окна. */
  itemLabel: string
}>()
const emit = defineEmits<{
  close: []
  /** Объект из списка изменён или удалён: счётчики на экране пора перечитать. */
  changed: []
}>()
const titleId = useId()

const records = ref<CatalogUsageRecord[]>([])
const loading = ref(true)
const errorMessage = ref('')

const search = ref('')
const filtered = computed(() => filterBySearch(records.value, search.value, (r) => [r.kind_label, r.name]))

// Значением вроде типа интерфейса пользуются сотни портов — список постраничный, как остальные списки приложения.
const { page, pageSize, pageSizeOptions, pageCount, pageItems, total, rangeFrom, rangeTo, setPage, setPageSize, resetPage } = usePagedList(
  () => filtered.value,
  { listId: 'catalogUsage' },
)
watch(search, () => resetPage())

async function load() {
  // Повторное чтение после правки объекта — без «Загрузка…»: список остаётся на экране.
  loading.value = records.value.length === 0
  errorMessage.value = ''
  try {
    records.value = await fetchCatalogUsage(props.resource, props.itemId)
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : 'Не удалось загрузить список'
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function refresh() {
  emit('changed')
  await load()
}

// Объект реестра открывает ту же форму, что и «Проверка данных»; запись справочника — форму справочника.
const editor = useFindingEditor(refresh, {
  missing: (name) => `«${name}» не найден — возможно, запись уже удалена`,
  saved: 'Сохранено',
})
const catalogs = useCatalogsStore()
const { notify, notifyError } = useToast()
const catalogRecord = ref<{ resource: string; item: Record<string, unknown> } | null>(null)

/** Куда смотреть в форме устройства: порт, его подинтерфейс или группа портов. */
function deviceFocus({ kind, id, target_port_id: portId }: CatalogUsageRecord): DeviceFocus {
  return { portId, subinterfaceId: kind === 'device_subinterface' ? id : null, groupId: kind === 'interface_group' ? id : null }
}

async function openRecord(record: CatalogUsageRecord) {
  const { target_type: type, target_id: id, name } = record
  if (!type || !id) return
  if (isEditableEntity(type)) return editor.open({ type, id, name, focus: deviceFocus(record) })
  try {
    await catalogs.ensureLoaded()
    const list = (catalogs.items[type as keyof typeof catalogs.items] ?? []) as unknown as Record<string, unknown>[]
    const item = list.find((entry) => entry.id === id)
    if (item) catalogRecord.value = { resource: type, item }
    else notify(catalogs.error ?? `«${name}» не найден — возможно, запись уже удалена`, 'error')
  } catch (err) {
    notifyError(err)
  }
}

async function onCatalogRecordChanged() {
  catalogRecord.value = null
  try {
    await catalogs.reload()
    await refresh()
  } catch (err) {
    notifyError(err)
  }
}
</script>

<template>
  <BaseModal @close="emit('close')">
    <div class="modal card" role="dialog" aria-modal="true" :aria-labelledby="titleId">
      <div class="modal-head">
        <h2 :id="titleId">Где используется «{{ itemLabel }}»</h2>
        <button type="button" class="icon-btn" aria-label="Закрыть" @click="emit('close')">
          <svg class="icon"><use href="/icons.svg#i-x" /></svg>
        </button>
      </div>

      <p v-if="loading" class="hint" role="status">Загрузка списка…</p>
      <div v-else-if="errorMessage" class="load-error" role="alert">
        <span>{{ errorMessage }}</span>
        <button type="button" class="btn btn-secondary" data-action="retry" @click="load">Повторить</button>
      </div>
      <p v-else-if="!records.length" class="hint">Это значение нигде не используется.</p>
      <template v-else>
        <div class="filter-bar list-toolbar">
          <div class="filter-fields">
            <div class="search-box">
              <svg class="icon"><use href="/icons.svg#i-search" /></svg>
              <input v-model="search" type="text" placeholder="Поиск по типу и названию…" aria-label="Поиск по списку использующих записей" />
            </div>
            <span v-if="search.trim()" class="found-count" role="status">Найдено {{ total }} из {{ records.length }}</span>
          </div>
        </div>
        <p v-if="!filtered.length" class="hint">По запросу «{{ search.trim() }}» ничего не найдено.</p>
        <ScrollableTableWrap v-else :label="`Записи, использующие «${itemLabel}»`">
          <table>
            <thead>
              <tr>
                <th class="col-kind">Тип записи</th>
                <th>Название</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="record in pageItems" :key="`${record.kind}:${record.id}`">
                <td class="col-kind">{{ record.kind_label }}</td>
                <td class="col-name">
                  <button
                    v-if="record.target_id"
                    type="button"
                    class="cell-text record-link"
                    v-truncate-tooltip
                    :disabled="editor.opening.value"
                    @click="openRecord(record)"
                  >
                    {{ record.name }}
                  </button>
                  <span v-else class="cell-text" v-truncate-tooltip>{{ record.name }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </ScrollableTableWrap>
        <PagedListFooter
          v-if="filtered.length"
          :page="page"
          :page-count="pageCount"
          :page-size="pageSize"
          :page-size-options="pageSizeOptions"
          :range-from="rangeFrom"
          :range-to="rangeTo"
          :total="total"
          @update:page="setPage"
          @update:page-size="setPageSize"
        />
      </template>
    </div>
  </BaseModal>

  <EntityEditorModals :editor="editor" />
  <CatalogRecordFormModal
    v-if="catalogRecord"
    :resource="catalogRecord.resource"
    :item="catalogRecord.item"
    @close="catalogRecord = null"
    @saved="onCatalogRecordChanged"
    @deleted="onCatalogRecordChanged"
  />
</template>

<style scoped>
.modal {
  width: 100%;
  max-width: 640px;
  padding: 20px 22px 18px;
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 14px;
}
.modal-head h2 {
  font-family: var(--font-display);
  font-size: 15px;
  margin: 0;
  min-width: 0;
  overflow-wrap: anywhere;
}
.hint {
  font-size: 12.5px;
  color: var(--ink-muted);
  margin: 0;
}
.load-error {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  background: var(--status-crit-soft, rgba(229, 72, 77, 0.12));
  color: var(--crit-ink);
  border-radius: var(--r-m);
  padding: 9px 12px;
  font-size: 12.5px;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th {
  text-align: left;
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
}
td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 12.5px;
}
.col-kind {
  width: 1%;
  white-space: nowrap;
}
.col-name {
  max-width: 0;
}
.record-link {
  width: 100%;
  padding: 0;
  border: 0;
  background: none;
  color: var(--ink);
  font: inherit;
  text-align: left;
  text-decoration: underline;
  cursor: pointer;
}
.cell-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
