<script setup lang="ts">
// Окно удаления физического устройства вместе с вложенными данными (DevicesView.vue). При открытии запрашивает у сервера предпросмотр
// (GET /devices/{id}/deletion-preview) и показывает три списка: что удалится вместе с устройством, что останется, но потеряет ссылку на него,
// и что мешает удалению (ВМ, контейнеры, размещение ИС) — пока мешающие записи есть, кнопка удаления заблокирована.
// Само удаление выполняет окно (DELETE /devices/{id}); после ответа сервера родитель получает событие deleted и закрывает окно.
import { onMounted, ref } from 'vue'
import { deleteDeviceWithNested, fetchDeviceDeletionPlan } from '../api/deviceDeletion'
import type { DeletionPlanEntry, Device, DeviceDeletionPlan } from '../api/types'
import { useToast } from '../composables/useToast'
import { ApiError } from '../api/client'
import BaseModal from './BaseModal.vue'
import DeviceDependentsPanel from './DeviceDependentsPanel.vue'

const props = defineProps<{ device: Device }>()
const emit = defineEmits<{ close: []; deleted: [device: Device] }>()

const { notifyError } = useToast()
const plan = ref<DeviceDeletionPlan | null>(null)
const loadError = ref('')
const busy = ref(false)

const title = `Удалить устройство «${props.device.system_name || props.device.serial_number}»?`

/** Предпросмотр запрашивается при открытии и после каждого переноса или отвязки: список мешающих записей уменьшается. */
async function loadPlan() {
  try {
    plan.value = await fetchDeviceDeletionPlan(props.device.id)
    loadError.value = ''
  } catch (err) {
    loadError.value = err instanceof ApiError || err instanceof Error ? err.message : String(err)
  }
}

onMounted(loadPlan)

/** «Gi0/1, Gi0/2, … и ещё 38»: сервер присылает первые названия, остальное — числом. */
function itemsText(entry: DeletionPlanEntry): string {
  if (!entry.items.length) return ''
  const rest = entry.count - entry.items.length
  return entry.items.join(', ') + (rest > 0 ? ` и ещё ${rest}` : '')
}

async function confirm() {
  if (busy.value || !plan.value?.can_delete) return
  busy.value = true
  try {
    await deleteDeviceWithNested(props.device.id)
    emit('deleted', props.device)
  } catch (err) {
    // 409 (устройство заняли, пока окно было открыто) и любые другие ошибки приходят с читаемым сообщением сервера.
    notifyError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseModal align="center" @close="emit('close')">
    <div class="delete-device card" role="dialog" aria-modal="true" aria-labelledby="delete-device-title">
      <div class="modal-head">
        <h2 id="delete-device-title">{{ title }}</h2>
        <button type="button" class="icon-btn" aria-label="Закрыть" @click="emit('close')">
          <svg class="icon"><use href="/icons.svg#i-x" /></svg>
        </button>
      </div>

      <p v-if="loadError" class="state state-error" role="alert">Не удалось получить список удаляемых данных: {{ loadError }}</p>
      <p v-else-if="!plan" class="state">Загрузка…</p>
      <template v-else>
        <section v-if="plan.blockers.length" class="block block-blockers" aria-label="Мешает удалению">
          <h3>Удалить нельзя: устройство используется</h3>
          <p class="hint">
            ВМ, контейнеры и информационные системы — самостоятельные записи, вместе с устройством они не удаляются. Выберите их и перенесите на другое
            устройство или отвяжите.
          </p>
          <DeviceDependentsPanel :device-id="device.id" :entries="plan.blockers" @resolved="loadPlan" />
        </section>

        <section class="block" aria-label="Будет удалено">
          <h3>Вместе с устройством будет удалено</h3>
          <ul v-if="plan.delete.length">
            <li v-for="entry in plan.delete" :key="entry.key">
              <strong>{{ entry.label }}: {{ entry.count }}</strong>
              <span v-if="entry.items.length" class="items">{{ itemsText(entry) }}</span>
            </li>
          </ul>
          <p v-else class="hint">Вложенных данных нет — удалится только запись устройства.</p>
        </section>

        <section v-if="plan.detach.length" class="block" aria-label="Будет отвязано">
          <h3>Останется, но будет отвязано от устройства</h3>
          <ul>
            <li v-for="entry in plan.detach" :key="entry.key">
              <strong>{{ entry.label }}: {{ entry.count }}</strong>
              <span v-if="entry.items.length" class="items">{{ itemsText(entry) }}</span>
            </li>
          </ul>
        </section>

        <p v-if="plan.can_delete" class="hint irreversible">Действие необратимо. Всё перечисленное удаляется одной операцией: при ошибке не удалится ничего.</p>
      </template>

      <div class="actions">
        <button type="button" class="btn btn-secondary" :disabled="busy" @click="emit('close')">Отмена</button>
        <button type="button" class="btn btn-danger" :disabled="busy || !plan?.can_delete" @click="confirm">Удалить устройство</button>
      </div>
    </div>
  </BaseModal>
</template>

<style scoped>
.delete-device {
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
.block-blockers {
  padding: 10px 12px;
  border: 1px solid var(--status-crit);
  border-radius: var(--r-s);
}
.block-blockers h3 {
  color: var(--status-crit);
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
