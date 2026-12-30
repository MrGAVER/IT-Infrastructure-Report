<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch, ref } from 'vue'
import { useAuditLogStore, ACTION_LABELS } from '../stores/auditLog'
import { useCatalogsStore } from '../stores/catalogs'
import { api } from '../api/client'
import { downloadFile } from '../api/downloadFile'
import { useAuthStore } from '../stores/auth'
import { resetRegistryStores } from '../utils/resetRegistryStores'
import type { AuditLogEntry } from '../api/types'
import { useToast } from '../composables/useToast'
import AuditSettingsButton from '../components/AuditSettingsButton.vue'
import PageSizeSelect from '../components/PageSizeSelect.vue'
import PagerNav from '../components/PagerNav.vue'
import StatCard from '../components/StatCard.vue'
import ScrollableTableWrap from '../components/ScrollableTableWrap.vue'
import ListEmptyRow from '../components/ListEmptyRow.vue'
import { debounce } from '../utils/debounce'
import { formatServerDateTime } from '../utils/dateTime'

const log = useAuditLogStore()
const catalogs = useCatalogsStore()
const { notify, notifyError } = useToast()
const auth = useAuthStore()
const restoringId = ref('')

/** Возвращает в реестр всё удалённое по снимку записи журнала; разделы после этого перечитывают свои данные. */
async function restore(entry: AuditLogEntry) {
  if (restoringId.value || !confirm('Восстановить удалённое по этому снимку?')) return
  restoringId.value = entry.id
  try {
    const done = await api.post<{ rows: number; skipped_links: number; busy_addresses?: string[]; duplicate_name?: string | null }>(
      `/audit-log/${encodeURIComponent(entry.id)}/restore`,
      {},
    )
    const skipped = done.skipped_links ? `; не возвращено ссылок (уже заняты другими): ${done.skipped_links}` : ''
    notify(`Восстановлено строк: ${done.rows}${skipped}`, 'success')
    if (done.busy_addresses?.length) notify(`Эти адреса теперь заняты и другими записями: ${done.busy_addresses.join(', ')}`, 'warning')
    if (done.duplicate_name) notify(`Системное имя «${done.duplicate_name}» теперь есть и у другого устройства`, 'warning')
    resetRegistryStores()
    await Promise.all([catalogs.reload(), log.load()])
  } catch (err) {
    notifyError(err)
  } finally {
    restoringId.value = ''
  }
}

/** Всё удалённое вместе с записью — JSON-файлом. */
async function downloadSnapshot(entry: AuditLogEntry) {
  try {
    await downloadFile(`/api/v1/audit-log/${encodeURIComponent(entry.id)}/snapshot`, `удалённое-${entry.entity_id.slice(0, 8)}.json`)
  } catch (err) {
    notifyError(err)
  }
}

onMounted(async () => {
  // Журнал только растёт, поэтому при каждом открытии экрана читаем актуальную страницу, а не кэш.
  await Promise.all([log.load(), catalogs.ensureLoaded()])
})

// Поиск уходит на сервер, поэтому не на каждую букву. Смена фильтра — сразу и отменяет ещё не
// отправленный поиск: иначе после неё мог бы уйти лишний запрос со старой строкой.
const SEARCH_DEBOUNCE_MS = 300
const searchDebounced = debounce(() => void log.applyFilters(), SEARCH_DEBOUNCE_MS)
watch(
  () => log.search,
  () => searchDebounced(),
)
watch(
  () => [log.actionFilter, log.entityTypeFilter],
  () => {
    searchDebounced.cancel()
    void log.applyFilters()
  },
)
onBeforeUnmount(() => searchDebounced.cancel())
</script>

<template>
  <div class="audit-view">
    <div class="stat-row">
      <StatCard :value="log.summary.total" label="Всего записей" />
      <StatCard :value="log.countByAction('CREATE')" label="Создано" />
      <StatCard :value="log.countByAction('UPDATE')" label="Изменено" />
      <StatCard :value="log.countByAction('DELETE')" label="Удалено" tone="warn" />
    </div>

    <div class="filter-bar">
      <div class="search-box">
        <svg class="icon"><use href="/icons.svg#i-search" /></svg>
        <input v-model="log.search" type="text" placeholder="Поиск по деталям, id записи…" />
      </div>
      <select v-model="log.entityTypeFilter" class="fbtn">
        <option value="">Раздел: все</option>
        <option v-for="key in log.entityTypes" :key="key" :value="key">{{ catalogs.resourceLabel(key) }}</option>
      </select>
      <div class="chip-group">
        <button :class="{ on: log.actionFilter === 'all' }" @click="log.actionFilter = 'all'">Все</button>
        <button
          v-for="(label, key) in ACTION_LABELS"
          :key="key"
          :class="{ on: log.actionFilter === key }"
          @click="log.actionFilter = key as typeof log.actionFilter"
        >
          {{ label }}
        </button>
      </div>
      <div class="spacer"></div>
      <!-- Сохранение настроек пишет запись в журнал, а новый срок сразу очищает его: страница и счётчики устарели — перечитываем. -->
      <AuditSettingsButton @saved="log.reload()" />
      <button class="btn btn-secondary" :disabled="log.loading" @click="log.reload()">
        <svg class="icon"><use href="/icons.svg#i-refresh" /></svg>
        Обновить
      </button>
    </div>

    <div class="table-card card">
      <div v-if="log.error" class="error-banner">
        <svg class="icon"><use href="/icons.svg#i-alert" /></svg>
        {{ log.error }}
      </div>
      <div v-else-if="log.loading && !log.loaded" class="loading-banner">Загрузка журнала аудита…</div>
      <ScrollableTableWrap v-else label="Журнал аудита">
        <table>
          <thead>
            <tr>
              <th>Дата и время</th>
              <th>Пользователь</th>
              <th>Раздел</th>
              <th>Действие</th>
              <th>ID записи</th>
              <th>Детали</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="e in log.items" :key="e.id">
              <td class="mono when-cell">{{ formatServerDateTime(e.created_at) }}</td>
              <td class="actor-cell" :title="e.actor_ip ? `IP-адрес: ${e.actor_ip}` : undefined">{{ e.actor_username || '—' }}</td>
              <td>{{ catalogs.resourceLabel(e.entity_type) }}</td>
              <td>
                <span class="action-badge" :class="e.action.toLowerCase()">{{ ACTION_LABELS[e.action] ?? e.action }}</span>
              </td>
              <td class="mono id-cell" :title="e.entity_id">{{ e.entity_id.slice(0, 8) }}…</td>
              <td class="details-cell">
                {{ e.details || '—' }}
                <div v-if="e.has_snapshot" class="snapshot-actions">
                  <button type="button" class="btn btn-secondary snapshot-btn" @click="downloadSnapshot(e)">Скачать снимок</button>
                  <button v-if="auth.canWrite" type="button" class="btn btn-secondary restore-btn" :disabled="restoringId === e.id" @click="restore(e)">
                    Восстановить
                  </button>
                </div>
              </td>
            </tr>
            <!-- Журнал пишет само приложение, поэтому у пустого журнала нет кнопки создания записи. summary — по всему журналу. -->
            <ListEmptyRow
              v-if="!log.items.length"
              :colspan="6"
              :registry-empty="log.summary.total === 0"
              empty-text="В журнале аудита пока нет записей."
              @reset="log.resetFilters()"
            />
          </tbody>
        </table>
      </ScrollableTableWrap>
      <div class="table-foot">
        <span
          >Показано {{ log.items.length ? (log.page - 1) * log.pageSize + 1 : 0 }}–{{ (log.page - 1) * log.pageSize + log.items.length }} из
          {{ log.total }}</span
        >
        <PageSizeSelect :model-value="log.pageSize" :options="log.pageSizeOptions" @update:model-value="log.setPageSize" />
        <PagerNav :page="log.page" :page-count="log.pageCount" @update:page="log.setPage" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.stat-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 18px;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-bottom: 14px;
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
  /* Длинный плейсхолдер/запрос обрезается многоточием, а не посреди буквы. */
  text-overflow: ellipsis;
}
.fbtn {
  /* Нативный <select> по умолчанию раскрывается до самой длинной опции и на телефоне может выйти за правый край экрана. */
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
  font-weight: 700;
}
.spacer {
  flex: 1;
}
table {
  width: 100%;
  border-collapse: collapse;
  min-width: 780px;
}
thead th {
  text-align: left;
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-2);
  font-weight: 600;
  white-space: nowrap;
}
tbody td {
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  font-size: 12.5px;
  vertical-align: top;
}
tbody tr:last-child td {
  border-bottom: none;
}
tbody tr:hover td {
  background: var(--surface-2);
}
.when-cell {
  white-space: nowrap;
  color: var(--ink-muted);
}
.id-cell {
  color: var(--ink-muted);
  cursor: help;
}
.actor-cell {
  white-space: nowrap;
}
.details-cell {
  color: var(--ink-muted);
  max-width: 340px;
}
.snapshot-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.action-badge {
  display: inline-flex;
  padding: 3px 9px;
  border-radius: 20px;
  font-size: 11px;
  font-weight: 600;
}
.action-badge.create {
  background: var(--status-ok-soft, rgba(51, 201, 167, 0.15));
  color: var(--status-ok);
}
.action-badge.update {
  color: var(--brand-ink);
  background: var(--brand-soft);
}
.action-badge.delete {
  background: var(--status-crit-soft, rgba(229, 72, 77, 0.15));
  color: var(--crit-ink);
}
.action-badge.sync {
  background: var(--status-warn-soft, rgba(232, 163, 61, 0.15));
  color: var(--status-warn);
}
.error-banner {
  display: flex;
  align-items: center;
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
    grid-template-columns: repeat(2, 1fr);
  }
}
/* Телефон (то же ≤760px, что у мобильного меню): поиск занимает всю строку, чтобы плейсхолдер помещался, а группа
 * кнопок переносится на новую строку вместо обрезки. Разделители между кнопками рисует gap на фоне цвета рамки. */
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
