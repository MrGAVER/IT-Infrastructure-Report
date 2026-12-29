<script setup lang="ts">
// Таблица записей выбранного справочника («Другие справочники»): колонки по полям справочника, число использований
// (по клику — их список, открывает родитель) и кнопка правки.
import type { QuickField } from '../quickAdd/schema'
import { vTruncateTooltip } from '../directives/truncateTooltip'
import ScrollableTableWrap from './ScrollableTableWrap.vue'

type CatalogRecord = Record<string, unknown>

const props = defineProps<{
  label: string
  fields: QuickField[]
  records: CatalogRecord[]
  cellValue: (record: CatalogRecord, field: QuickField) => string
  canWrite: boolean
  /** id записи → число использований; null — ещё не загружено или не загрузилось (см. usageFailed). */
  usageCounts: Record<string, number> | null
  usageFailed: boolean
}>()
defineEmits<{ edit: [record: CatalogRecord]; usage: [record: CatalogRecord] }>()

function usageCount(record: CatalogRecord): number | null {
  return props.usageCounts ? (props.usageCounts[String(record.id)] ?? 0) : null
}
</script>

<template>
  <ScrollableTableWrap :label="label">
    <table>
      <thead>
        <tr>
          <th v-for="f in fields" :key="f.name">{{ f.label }}</th>
          <th class="col-usage">Используется</th>
          <th class="col-actions"></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="record in records" :key="String(record.id)">
          <td v-for="f in fields" :key="f.name">
            <span class="cell-text" v-truncate-tooltip>{{ cellValue(record, f) }}</span>
          </td>
          <td class="col-usage">
            <button
              v-if="usageCount(record)"
              type="button"
              class="usage-link"
              :aria-label="`Используется в записях: ${usageCount(record)}. Показать список`"
              title="Показать список"
              @click="$emit('usage', record)"
            >
              {{ usageCount(record) }}
            </button>
            <span v-else class="usage-none" :title="usageFailed ? 'Не удалось подсчитать использование' : undefined">
              {{ usageCount(record) ?? (usageFailed ? '—' : '…') }}
            </span>
          </td>
          <td class="col-actions">
            <button type="button" class="icon-btn" :aria-label="canWrite ? 'Редактировать' : 'Просмотр'" @click="$emit('edit', record)">
              <svg class="icon"><use :href="canWrite ? '/icons.svg#i-edit' : '/icons.svg#i-file'" /></svg>
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </ScrollableTableWrap>
</template>

<style scoped>
table {
  width: 100%;
  border-collapse: collapse;
}
thead th {
  text-align: left;
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
}
tbody td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 12.5px;
  vertical-align: middle;
  /* max-width: 0 делает колонки «гибкими»: ширина делится между ними по содержимому, а длинный текст обрезается
   * многоточием (.cell-text) с подсказкой v-truncate-tooltip. Раньше стояло 260px на каждую колонку: у справочников
   * с 4–5 колонками сумма превышала ширину .table-wrap, и кнопка «Редактировать» уезжала за край. min-width не даёт
   * колонкам схлопнуться до нечитаемой ширины на узких экранах — там таблица прокручивается по горизонтали. */
  min-width: 96px;
  max-width: 0;
}
tbody tr:last-child td {
  border-bottom: none;
}
.cell-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* Колонка действий закреплена у правого края: если таблица всё же шире экрана (узкое окно), кнопка остаётся
 * видимой без горизонтальной прокрутки. Фон нужен, чтобы под закреплённой ячейкой не просвечивал прокручиваемый текст. */
.col-actions {
  width: 1%;
  min-width: 0;
  max-width: none;
  text-align: right;
  position: sticky;
  right: 0;
  background: var(--surface);
}

.col-usage {
  width: 1%;
  min-width: 0;
  max-width: none;
  white-space: nowrap;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.usage-link {
  min-width: 28px;
  min-height: 24px;
  padding: 2px 8px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--ink);
  font: inherit;
  font-weight: 600;
  text-decoration: underline;
  cursor: pointer;
}
.usage-link:hover {
  background: var(--surface-3);
}
.usage-none {
  padding-right: 9px;
  color: var(--ink-muted);
}
</style>
