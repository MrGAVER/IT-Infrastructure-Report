<script setup lang="ts">
// Окно удаления стека, домена VLAN, типа устройства, ВМ или контейнера: предпросмотр, перенос или отвязка того, что мешает, и само
// удаление. Каркас — DeletionPlanDialog.vue; после удаления родитель получает deleted и обновляет свой список.
import { onMounted, ref } from 'vue'
import { deleteCascade, fetchCascadePlan, resolveWorkloadDependents, type CascadeResource } from '../api/cascadeDeletion'
import { listAllResource } from '../api/client'
import { useDeletionPlan } from '../composables/useDeletionPlan'
import { sortOptionsByLabel } from '../utils/selectOptions'
import DeletionPlanDialog from './DeletionPlanDialog.vue'
import DependentsPanel from './DependentsPanel.vue'

const props = defineProps<{ resource: CascadeResource; recordId: string; recordName: string }>()
const emit = defineEmits<{ close: []; deleted: [id: string] }>()

const TEXTS: Record<CascadeResource, { title: string; confirm: string; heading: string; empty: string }> = {
  'device-stacks': {
    title: 'Удалить стек',
    confirm: 'Удалить стек',
    heading: 'Вместе со стеком будет удалено',
    empty: 'Общих настроек у стека нет — удалится только сам стек.',
  },
  'vlan-domains': {
    title: 'Удалить домен VLAN',
    confirm: 'Удалить домен',
    heading: 'Вместе с доменом будет удалено',
    empty: 'Удалится только сам домен: устройства и VLAN остаются.',
  },
  'device-types': {
    title: 'Удалить тип устройства',
    confirm: 'Удалить тип',
    heading: 'Вместе с типом будет удалено',
    empty: 'Вложенных данных нет — удалится только запись типа.',
  },
  vms: {
    title: 'Удалить виртуальную машину',
    confirm: 'Удалить ВМ',
    heading: 'Вместе с виртуальной машиной будет удалено',
    empty: 'Вложенных данных нет — удалится только запись виртуальной машины.',
  },
  containers: {
    title: 'Удалить контейнер',
    confirm: 'Удалить контейнер',
    heading: 'Вместе с контейнером будет удалено',
    empty: 'Вложенных данных нет — удалится только запись контейнера.',
  },
}
const text = TEXTS[props.resource]
/** ВМ и контейнер переносят зависимые записи на другую ВМ или контейнер; у типа устройства тип меняют в самих записях. */
const host = props.resource === 'vms' || props.resource === 'containers' ? props.resource : null

const { plan, loadError, busy, load, confirm } = useDeletionPlan({
  fetchPlan: () => fetchCascadePlan(props.resource, props.recordId),
  remove: (p) => deleteCascade(props.resource, props.recordId, p.token),
  onRemoved: () => emit('deleted', props.recordId),
  isAllowed: (p) => p.can_delete,
})

const options = ref<{ value: string; label: string }[]>([])
onMounted(async () => {
  if (!host) return
  const { items } = await listAllResource<{ id: string; name: string }>(host)
  options.value = sortOptionsByLabel(items.filter((i) => i.id !== props.recordId).map((i) => ({ value: i.id, label: i.name })))
})

async function resolve(action: 'move' | 'unbind', targetId: string, ids: Record<string, string[]>) {
  const done = await resolveWorkloadDependents(host!, props.recordId, {
    action,
    ...(action === 'move' ? { target_id: targetId } : {}),
    container_ids: ids.containers ?? [],
    information_system_ids: ids.is_sources ?? [],
  })
  return done.containers + done.information_systems
}
</script>

<template>
  <DeletionPlanDialog
    :name="resource"
    :title="`${text.title} «${recordName}»?`"
    :plan="plan"
    :load-error="loadError"
    :busy="busy"
    :can-delete="!!plan?.can_delete"
    :confirm-label="text.confirm"
    :delete-heading="text.heading"
    :empty-text="text.empty"
    detach-heading="Останется в реестре"
    @close="emit('close')"
    @confirm="confirm"
  >
    <template #blockers>
      <section v-if="plan?.blockers.length" class="block-blockers" aria-label="Мешает удалению">
        <h3>Удалить пока нельзя: запись используется</h3>
        <DependentsPanel
          v-if="host"
          :entries="plan.blockers"
          :targets="() => options"
          :target-placeholder="host === 'vms' ? 'Перенести на ВМ…' : 'Перенести на контейнер…'"
          hint="Отвязанные записи останутся в реестре и будут отмечены в проверке данных."
          :resolve="resolve"
          @resolved="load"
        />
        <template v-else>
          <p class="hint">Сначала смените тип у этих устройств и моделей.</p>
          <ul>
            <li v-for="entry in plan.blockers" :key="entry.key">{{ entry.label }}: {{ entry.count }} — {{ entry.items.join(', ') }}</li>
          </ul>
        </template>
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
.block-blockers ul {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  overflow-wrap: anywhere;
}
.hint {
  margin: 0 0 6px;
  font-size: 12px;
  color: var(--ink-muted);
}
</style>
