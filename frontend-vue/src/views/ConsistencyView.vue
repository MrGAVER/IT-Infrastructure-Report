<script setup lang="ts">
// «Проверка данных»: противоречия между записями реестра и пробелы, из-за которых листы отчёта выйдут неполными.
// Находки считает сервер (backend/app/services/consistency/engine.py); экран только показывает их и ведёт в раздел, где объект
// исправляют. Ничего не меняется автоматически: какая из двух версий данных верна, решает человек.
import { computed, inject, onMounted, ref } from 'vue'
import { routeLocationKey } from 'vue-router'
import { CATEGORY_LABELS, SEVERITY_LABELS, SHEET_LABELS } from '../api/consistency'
import type { ConsistencyFinding } from '../api/consistency'
import ApproveFindingModal from '../components/ApproveFindingModal.vue'
import ConfirmActionModal from '../components/ConfirmActionModal.vue'
import ConnectionFormModal from '../components/ConnectionFormModal.vue'
import ConsistencyFindingsTable from '../components/ConsistencyFindingsTable.vue'
import ContainerFormModal from '../components/ContainerFormModal.vue'
import DataLoadNotice from '../components/DataLoadNotice.vue'
import DeviceFormModal from '../components/DeviceFormModal.vue'
import InformationSystemFormModal from '../components/InformationSystemFormModal.vue'
import PageSizeSelect from '../components/PageSizeSelect.vue'
import PagerNav from '../components/PagerNav.vue'
import StatCard from '../components/StatCard.vue'
import VMFormModal from '../components/VMFormModal.vue'
import { useConsistencyReport } from '../composables/useConsistencyReport'
import { useFindingEditor } from '../composables/useFindingEditor'
import { pluralRu } from '../utils/plural'
import { useAuthStore } from '../stores/auth'
import { filtersFromQuery } from '../utils/consistencyFilter'
import { PAGE_SIZE_OPTIONS } from '../utils/pageSize'

const auth = useAuthStore()
const state = useConsistencyReport()
const { filters, report } = state

// Выборка из параметров ссылки (блок «Готовность отчёта» ведёт сюда с ?sheet=…). Роутер может быть не установлен (тесты), поэтому inject с запасным null.
Object.assign(filters, filtersFromQuery(inject(routeLocationKey, null)?.query ?? {}))

// Нажатие на имя объекта открывает его окно редактирования; после сохранения проверка запускается заново.
const editor = useFindingEditor(state.load)
// Находки, для которых открыто окно одобрения: одна (кнопка в строке) или все подходящие под фильтры (null — окно закрыто).
const approving = ref<ConsistencyFinding[] | null>(null)

onMounted(state.load)

async function confirmApproval(comment: string | null): Promise<void> {
  const items = approving.value
  if (!items) return
  const done = items.length === 1 ? await state.approve(items[0], comment) : await state.approveMany(items, comment)
  if (done) approving.value = null
}

// «Одобрить все найденные»: все требующие внимания проблемы, подходящие под текущие фильтры, — на всех страницах, а не только на видимой.
const approvable = computed(() => state.filtered.value.filter((item) => !item.approved))
// «Отозвать все одобрения»: одобренные проблемы, подходящие под текущие фильтры, — на всех страницах.
const revocable = computed(() => state.filtered.value.filter((item) => item.approved))
const stale = computed(() => state.report.value?.stale_approvals ?? 0)
// Какое действие ждёт подтверждения в окне (null — окно закрыто).
const confirming = ref<'revoke' | 'stale' | null>(null)
const approvalsWord = (n: number) => `${n} ${pluralRu(n, ['одобрение', 'одобрения', 'одобрений'])}`

const confirmTexts = computed(() =>
  confirming.value === 'stale'
    ? {
        title: 'Удалить устаревшие одобрения?',
        message: `Устаревшим одобрениям (${stale.value}) уже не соответствует ни одна проблема: её исправили или она изменилась. Они ничего не скрывают, но подействовали бы снова, если бы такая же проблема появилась вновь. Записи будут удалены, действие попадёт в журнал аудита.`,
        confirmLabel: `Удалить (${stale.value})`,
      }
    : {
        title: `Отозвать ${approvalsWord(revocable.value.length)}?`,
        message:
          'Отзываются все одобрения, подходящие под текущие фильтры, а не только показанные на этой странице: эти проблемы снова станут требовать внимания.',
        confirmLabel: `Отозвать все (${revocable.value.length})`,
      },
)

async function confirmAction(): Promise<void> {
  const action = confirming.value
  if (!action) return
  const done = action === 'stale' ? await state.removeStale() : await state.revokeMany(revocable.value)
  if (done) confirming.value = null
}

const emptyText = computed(() =>
  state.counts.value.approved > 0 && state.counts.value.total === 0 ? 'Все найденные проблемы одобрены.' : 'Противоречий и пробелов в данных не найдено.',
)
const sheetLabel = (sheet: number) => SHEET_LABELS[sheet] ?? `Лист ${sheet}`
const firstShown = computed(() => (state.pageItems.value.length ? (state.page.value - 1) * state.pageSize.value + 1 : 0))
const lastShown = computed(() => (state.page.value - 1) * state.pageSize.value + state.pageItems.value.length)
</script>

<template>
  <div class="consistency-view">
    <div class="stat-row">
      <StatCard :value="report ? state.counts.value.total : '—'" label="Требуют внимания" />
      <StatCard :value="state.counts.value.error" label="Ошибки" tone="warn" />
      <StatCard :value="state.counts.value.warning" label="Предупреждения" />
      <StatCard :value="state.counts.value.info" label="Сведения" />
      <StatCard :value="state.counts.value.approved" label="Одобрено" />
    </div>
    <!-- При усечении счётчики считаются по загруженной части: без подписи они выглядели бы как итог по всему реестру. -->
    <p v-if="report?.truncated" class="counts-note" data-testid="counts-note">
      Счётчики — по загруженным {{ report.findings.length }} из {{ report.total }} находок.
    </p>

    <!-- Устаревшие одобрения ничего не скрывают, но подействовали бы снова, если такая же проблема появится вновь: пишущему предлагаем их убрать. -->
    <div v-if="auth.canWrite && stale > 0" class="stale-notice" role="status">
      <span>Устаревших одобрений: {{ stale }} — им уже не соответствует ни одна проблема (её исправили или она изменилась).</span>
      <button type="button" class="btn btn-secondary" :disabled="state.busy.value !== null" @click="confirming = 'stale'">Удалить устаревшие</button>
    </div>

    <DataLoadNotice
      v-if="report?.truncated"
      kind="incomplete"
      what="находок"
      :loaded="report.returned"
      :total="report.total"
      hint="Остальные не видны на экране; исправьте показанные и обновите проверку."
    />

    <div class="filter-bar">
      <div class="search-box">
        <svg class="icon"><use href="/icons.svg#i-search" /></svg>
        <input v-model="filters.search" type="text" placeholder="Поиск по объекту и описанию…" aria-label="Поиск по находкам" />
      </div>
      <select v-model="filters.category" class="fbtn" aria-label="Категория">
        <option value="">Категория: все</option>
        <option v-for="(label, key) in CATEGORY_LABELS" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model="filters.sheet" class="fbtn" aria-label="Лист отчёта">
        <option value="">Лист отчёта: все</option>
        <option v-for="sheet in state.sheets.value" :key="sheet" :value="sheet">{{ sheetLabel(sheet) }}</option>
      </select>
      <select v-model="filters.rule" class="fbtn" aria-label="Правило">
        <option value="">Правило: все</option>
        <option v-for="option in state.ruleOptions.value" :key="option.code" :value="option.code">{{ option.title }}</option>
      </select>
      <div class="chip-group" role="group" aria-label="Одобрение">
        <button type="button" :class="{ on: filters.approval === 'active' }" @click="filters.approval = 'active'">
          Требуют внимания ({{ state.counts.value.total }})
        </button>
        <button type="button" :class="{ on: filters.approval === 'approved' }" @click="filters.approval = 'approved'">
          Одобренные ({{ state.counts.value.approved }})
        </button>
        <button type="button" :class="{ on: filters.approval === 'all' }" @click="filters.approval = 'all'">Все</button>
      </div>
      <div class="chip-group" role="group" aria-label="Важность">
        <button type="button" :class="{ on: filters.severity === 'all' }" @click="filters.severity = 'all'">Все</button>
        <button v-for="(label, key) in SEVERITY_LABELS" :key="key" type="button" :class="{ on: filters.severity === key }" @click="filters.severity = key">
          {{ label }}
        </button>
      </div>
      <div class="spacer"></div>
      <button
        v-if="auth.canWrite && filters.approval !== 'active'"
        type="button"
        class="btn btn-secondary"
        :disabled="state.busy.value !== null || revocable.length === 0"
        @click="confirming = 'revoke'"
      >
        Отозвать все одобрения ({{ revocable.length }})
      </button>
      <button
        v-if="auth.canWrite && filters.approval !== 'approved'"
        type="button"
        class="btn btn-secondary"
        :disabled="state.busy.value !== null || approvable.length === 0"
        @click="approving = approvable"
      >
        Одобрить все найденные ({{ approvable.length }})
      </button>
      <button type="button" class="btn btn-secondary" :disabled="state.loading.value" @click="state.load()">
        <svg class="icon"><use href="/icons.svg#i-refresh" /></svg>
        Проверить заново
      </button>
    </div>

    <div class="table-card card">
      <div v-if="state.errorText.value" class="error-banner" role="alert">
        <svg class="icon"><use href="/icons.svg#i-alert" /></svg>
        <span>Не удалось выполнить проверку: {{ state.errorText.value }}</span>
        <button type="button" class="btn btn-secondary" :disabled="state.loading.value" @click="state.load()">Повторить</button>
      </div>
      <div v-else-if="!report" class="loading-banner">Проверяем данные…</div>
      <ConsistencyFindingsTable
        v-else
        :items="state.pageItems.value"
        :can-write="auth.canWrite"
        :busy="state.busy.value !== null"
        :opening="editor.opening.value"
        :rule-title="state.ruleTitle"
        :registry-empty="!state.filtersActive.value"
        :empty-text="emptyText"
        @approve="(item) => (approving = [item])"
        @revoke="state.revoke"
        @open="editor.open"
        @reset="state.resetFilters()"
      />
      <div v-if="report" class="table-foot">
        <span>Показано {{ firstShown }}–{{ lastShown }} из {{ state.filtered.value.length }}</span>
        <PageSizeSelect :model-value="state.pageSize.value" :options="[...PAGE_SIZE_OPTIONS]" @update:model-value="state.setPageSize" />
        <PagerNav :page="state.page.value" :page-count="state.pageCount.value" @update:page="state.setPage" />
      </div>
    </div>

    <ConfirmActionModal
      v-if="confirming"
      :title="confirmTexts.title"
      :message="confirmTexts.message"
      :confirm-label="confirmTexts.confirmLabel"
      :busy="state.busy.value !== null"
      @close="confirming = null"
      @confirm="confirmAction"
    />
    <ApproveFindingModal v-if="approving" :findings="approving" :busy="state.busy.value !== null" @close="approving = null" @confirm="confirmApproval" />
    <DeviceFormModal v-if="editor.device.value" :device="editor.device.value" @close="editor.close()" @saved="editor.saved('physical_device')" />
    <VMFormModal v-if="editor.vm.value" :vm="editor.vm.value" @close="editor.close()" @saved="editor.saved('virtual_machine')" />
    <ContainerFormModal v-if="editor.container.value" :container="editor.container.value" @close="editor.close()" @saved="editor.saved('container')" />
    <ConnectionFormModal v-if="editor.connection.value" :connection="editor.connection.value" @close="editor.close()" @saved="editor.saved('connection')" />
    <InformationSystemFormModal v-if="editor.system.value" :system="editor.system.value" @close="editor.close()" @saved="editor.saved('information_system')" />
  </div>
</template>

<style scoped>
.counts-note {
  margin: 0 0 12px;
  color: var(--text-muted, #6b7280);
  font-size: 13px;
}

.stat-row {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 12px;
  margin-bottom: 18px;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin: 14px 0;
}
.search-box {
  display: flex;
  align-items: center;
  gap: 6px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  padding: 7px 10px;
  min-width: 220px;
}
.search-box .icon {
  color: var(--ink-muted);
}
.search-box input {
  border: none;
  background: transparent;
  outline: none;
  color: var(--ink);
  font-size: 12.5px;
  width: 100%;
  min-width: 0;
  text-overflow: ellipsis;
}
.fbtn {
  min-width: 0;
  max-width: 100%;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  padding: 7px 11px;
  font-size: 12px;
  color: var(--ink);
  font-family: inherit;
  font-weight: 500;
}
.chip-group {
  display: flex;
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  overflow: hidden;
}
.chip-group button {
  border: none;
  background: var(--surface);
  padding: 7px 11px;
  font-size: 12px;
  color: var(--ink-muted);
  font-weight: 500;
  border-right: 1px solid var(--border);
  white-space: nowrap;
}
.chip-group button:last-child {
  border-right: none;
}
.chip-group button.on {
  background: var(--brand-soft);
  color: var(--brand-ink);
}
.spacer {
  flex: 1;
}
.stale-notice {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin: 0 0 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  background: var(--surface-2);
  font-size: 12.5px;
  color: var(--ink-muted);
}
.error-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 14px;
  color: var(--status-crit);
  font-size: 13px;
}
.loading-banner {
  padding: 24px;
  text-align: center;
  color: var(--ink-muted);
  font-size: 13px;
}
.table-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 14px;
  font-size: 11.5px;
  color: var(--ink-muted);
  gap: 12px;
  flex-wrap: wrap;
}
@media (max-width: 980px) {
  .stat-row {
    grid-template-columns: repeat(3, 1fr);
  }
}
@media (max-width: 760px) {
  .search-box {
    flex: 1 1 100%;
    min-width: 0;
  }
  .chip-group {
    flex-wrap: wrap;
    gap: 1px;
    background: var(--border);
    max-width: 100%;
  }
  .chip-group button {
    flex: 1 1 auto;
    border-right: none;
  }
}
</style>
