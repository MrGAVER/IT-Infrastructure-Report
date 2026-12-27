<script setup lang="ts">
// Каркас окна удаления с предпросмотром: что будет удалено, что останется без связи с записью, подтверждение.
// Данные и само удаление — у вызывающего окна (composables/useDeletionPlan.ts); мешающие удалению записи — в слоте blockers.
import type { DeletionPlanEntry } from '../api/types'
import BaseModal from './BaseModal.vue'

defineProps<{
  /** Вид записи латиницей: класс окна `delete-<name>` и id заголовка. */
  name: string
  title: string
  plan: { delete: DeletionPlanEntry[]; detach: DeletionPlanEntry[] } | null
  loadError: string
  busy: boolean
  canDelete: boolean
  confirmLabel: string
  deleteHeading: string
  emptyText: string
  detachHeading: string
}>()
const emit = defineEmits<{ close: []; confirm: [] }>()

/** «Gi0/1, Gi0/2, … и ещё 38»: сервер присылает первые названия, остальное — числом. */
function itemsText(entry: DeletionPlanEntry): string {
  if (!entry.items.length) return ''
  const rest = entry.count - entry.items.length
  return entry.items.join(', ') + (rest > 0 ? ` и ещё ${rest}` : '')
}
</script>

<template>
  <BaseModal align="center" @close="emit('close')">
    <div class="delete-dialog card" :class="`delete-${name}`" role="dialog" aria-modal="true" :aria-labelledby="`delete-${name}-title`">
      <div class="modal-head">
        <h2 :id="`delete-${name}-title`">{{ title }}</h2>
        <button type="button" class="icon-btn" aria-label="Закрыть" @click="emit('close')">
          <svg class="icon"><use href="/icons.svg#i-x" /></svg>
        </button>
      </div>

      <p v-if="loadError" class="state state-error" role="alert">Не удалось получить список удаляемых данных: {{ loadError }}</p>
      <p v-else-if="!plan" class="state">Загрузка…</p>
      <template v-else>
        <slot name="blockers" />

        <section class="block" aria-label="Будет удалено">
          <h3>{{ deleteHeading }}</h3>
          <ul v-if="plan.delete.length">
            <li v-for="entry in plan.delete" :key="entry.key">
              <strong>{{ entry.label }}: {{ entry.count }}</strong>
              <span v-if="entry.items.length" class="items">{{ itemsText(entry) }}</span>
            </li>
          </ul>
          <p v-else class="hint">{{ emptyText }}</p>
        </section>

        <section v-if="plan.detach.length" class="block" aria-label="Будет отвязано">
          <h3>{{ detachHeading }}</h3>
          <ul>
            <li v-for="entry in plan.detach" :key="entry.key">
              <strong>{{ entry.label }}: {{ entry.count }}</strong>
              <span v-if="entry.items.length" class="items">{{ itemsText(entry) }}</span>
            </li>
          </ul>
        </section>

        <p v-if="canDelete" class="hint irreversible">Действие необратимо. Удаление выполняется одной операцией: при ошибке не удалится ничего.</p>
      </template>

      <div class="actions">
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="emit('close')">Отмена</button>
        <button type="button" class="btn btn-danger" :disabled="busy || !canDelete" @click="emit('confirm')">{{ confirmLabel }}</button>
      </div>
    </div>
  </BaseModal>
</template>

<style scoped>
.delete-dialog {
  width: 100%;
  max-width: 560px;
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
  overflow-wrap: anywhere;
}
.state {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-muted);
}
.state-error {
  color: var(--status-crit);
}
.block {
  margin-bottom: 14px;
}
.block h3 {
  margin: 0 0 6px;
  font-size: 12.5px;
}
.block ul {
  margin: 0;
  padding-left: 18px;
  max-height: 32vh;
  overflow-y: auto;
  font-size: 12.5px;
}
.block li {
  margin-bottom: 3px;
}
.items {
  display: block;
  color: var(--ink-muted);
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
.hint {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}
.irreversible {
  margin-bottom: 0;
}
.actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 16px;
}
.btn-danger {
  background: transparent;
  border: 1px solid var(--status-crit);
  color: var(--status-crit);
}
.btn-danger:hover:not(:disabled) {
  background: var(--status-crit-soft, rgba(229, 72, 77, 0.12));
}
</style>
