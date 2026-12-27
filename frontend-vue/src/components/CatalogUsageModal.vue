<script setup lang="ts">
// Окно «где используется запись справочника»: открывается по числу в столбце «Используется» (OtherCatalogsView.vue).
import { onMounted, ref, useId } from 'vue'
import { fetchCatalogUsage } from '../api/catalogUsage'
import type { CatalogUsageRecord } from '../api/types'
import { usePagedList } from '../composables/usePagedList'
import { vTruncateTooltip } from '../directives/truncateTooltip'
import BaseModal from './BaseModal.vue'
import PagedListFooter from './PagedListFooter.vue'
import ScrollableTableWrap from './ScrollableTableWrap.vue'

const props = defineProps<{
  resource: string
  itemId: string
  /** Название записи справочника для заголовка окна. */
  itemLabel: string
}>()
const emit = defineEmits<{ close: [] }>()
const titleId = useId()

const records = ref<CatalogUsageRecord[]>([])
const loading = ref(true)
const errorMessage = ref('')

// Значением вроде типа интерфейса пользуются сотни портов — список постраничный, как остальные списки приложения.
const { page, pageSize, pageSizeOptions, pageCount, pageItems, total, rangeFrom, rangeTo, setPage, setPageSize } = usePagedList(() => records.value, {
  listId: 'catalogUsage',
})

async function load() {
  loading.value = true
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
        <ScrollableTableWrap :label="`Записи, использующие «${itemLabel}»`">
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
                  <span class="cell-text" v-truncate-tooltip>{{ record.name }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </ScrollableTableWrap>
        <PagedListFooter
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
.cell-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
