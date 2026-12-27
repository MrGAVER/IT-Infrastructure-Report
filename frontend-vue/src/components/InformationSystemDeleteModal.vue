<script setup lang="ts">
// Окно удаления информационной системы (InformationSystemsView.vue): предпросмотр (GET /information-systems/{id}/deletion-preview),
// подтверждение и удаление (DELETE /information-systems/{id}). После ответа сервера родитель получает deleted и закрывает окно.
import { deleteInformationSystemWithNested, fetchInformationSystemDeletionPlan } from '../api/informationSystemDeletion'
import type { InformationSystem } from '../api/types'
import { useDeletionPlan } from '../composables/useDeletionPlan'
import DeletionPlanDialog from './DeletionPlanDialog.vue'

const props = defineProps<{ system: InformationSystem }>()
const emit = defineEmits<{ close: []; deleted: [system: InformationSystem] }>()

const title = `Удалить информационную систему «${props.system.name}»?`

const { plan, loadError, busy, confirm } = useDeletionPlan({
  fetchPlan: () => fetchInformationSystemDeletionPlan(props.system.id),
  remove: (p) => deleteInformationSystemWithNested(props.system.id, p.token),
  onRemoved: () => emit('deleted', props.system),
})
</script>

<template>
  <DeletionPlanDialog
    name="system"
    :title="title"
    :plan="plan"
    :load-error="loadError"
    :busy="busy"
    :can-delete="!!plan"
    confirm-label="Удалить ИС"
    delete-heading="Вместе с информационной системой будет удалено"
    empty-text="Вложенных данных нет — удалится только запись информационной системы."
    detach-heading="Не удаляется: останется в реестре без связи с этой ИС"
    @close="emit('close')"
    @confirm="confirm"
  />
</template>
