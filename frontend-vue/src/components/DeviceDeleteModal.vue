<script setup lang="ts">
// Окно удаления физического устройства вместе с вложенными данными (DevicesView.vue). При открытии запрашивает у сервера предпросмотр
// (GET /devices/{id}/deletion-preview) и показывает три списка: что удалится вместе с устройством, что останется, но потеряет ссылку на него,
// и что мешает удалению (ВМ, контейнеры, размещение ИС) — пока мешающие записи есть, кнопка удаления заблокирована.
// Само удаление выполняет окно (DELETE /devices/{id}); после ответа сервера родитель получает событие deleted и закрывает окно.
import { deleteDeviceWithNested, fetchDeviceDeletionPlan } from '../api/deviceDeletion'
import type { Device } from '../api/types'
import { useDeletionPlan } from '../composables/useDeletionPlan'
import DeletionPlanDialog from './DeletionPlanDialog.vue'
import DeviceDependentsPanel from './DeviceDependentsPanel.vue'

const props = defineProps<{ device: Device }>()
const emit = defineEmits<{ close: []; deleted: [device: Device] }>()

const title = `Удалить устройство «${props.device.system_name || props.device.serial_number}»?`

/** load вызывается повторно после каждого переноса или отвязки: список мешающих записей уменьшается. */
const { plan, loadError, busy, load, confirm } = useDeletionPlan({
  fetchPlan: () => fetchDeviceDeletionPlan(props.device.id),
  remove: (p) => deleteDeviceWithNested(props.device.id, p.token),
  onRemoved: () => emit('deleted', props.device),
  isAllowed: (p) => p.can_delete,
})
</script>

<template>
  <DeletionPlanDialog
    name="device"
    :title="title"
    :plan="plan"
    :load-error="loadError"
    :busy="busy"
    :can-delete="!!plan?.can_delete"
    confirm-label="Удалить устройство"
    delete-heading="Вместе с устройством будет удалено"
    empty-text="Вложенных данных нет — удалится только запись устройства."
    detach-heading="Останется, но будет отвязано от устройства"
    @close="emit('close')"
    @confirm="confirm"
  >
    <template #blockers>
      <section v-if="plan?.blockers.length" class="block-blockers" aria-label="Мешает удалению">
        <h3>Удалить нельзя: устройство используется</h3>
        <p class="hint">
          ВМ, контейнеры и информационные системы — самостоятельные записи, вместе с устройством они не удаляются. Выберите их и перенесите на другое устройство
          или отвяжите.
        </p>
        <DeviceDependentsPanel :device-id="device.id" :entries="plan.blockers" @resolved="load" />
      </section>
    </template>
  </DeletionPlanDialog>
</template>

<style scoped>
.block-blockers {
  margin-bottom: 14px;
  padding: 10px 12px;
  border: 1px solid var(--status-crit);
  border-radius: var(--r-s);
}
.block-blockers h3 {
  margin: 0 0 6px;
  font-size: 12.5px;
  color: var(--status-crit);
}
.hint {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--ink-muted);
}
</style>
