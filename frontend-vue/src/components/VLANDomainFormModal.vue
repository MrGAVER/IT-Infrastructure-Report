<script setup lang="ts">
// Форма VLAN-домена. Помимо name/description/auto_sync здесь редактируются source_device_id и
// состав участников — иначе домен нельзя было бы синхронизировать (backend/app/api/vlan.py:
// sync_vlan_domain требует source_device_id), а добавить участника другим способом нельзя:
// сценария «Создать домен VLAN» в редакторе VLAN устройства (см. DeviceVlanListEditor.vue) нет.
//
// Управление составом доступно только при редактировании УЖЕ СУЩЕСТВУЮЩЕГО домена: добавление
// участника идёт через POST /vlan-domains/{id}/members, которому нужен реальный id домена —
// для новой записи его ещё нет. Сохраните домен один раз, затем откройте его снова, чтобы
// добавлять участников.
import { computed, reactive, ref, watch, useId } from 'vue'
import { api, createResource, deleteResource, listAllResource } from '../api/client'
import type { Device, VLANDomain, VLANDomainDeviceLink } from '../api/types'
import { useDevicesStore } from '../stores/devices'
import BaseModal from './BaseModal.vue'
import { useStaleRecordGuard } from '../composables/useStaleRecordGuard'
import DataLoadNotice from './DataLoadNotice.vue'
import { useReadOnlyForm } from '../composables/useReadOnlyForm'

// Роль без права записи (viewer) видит карточку в режиме просмотра: поля отключены, кнопки «Сохранить» нет.
const { readOnly } = useReadOnlyForm()

const props = defineProps<{ domain: VLANDomain | null }>()
const emit = defineEmits<{ close: []; saved: [] }>()
// Доступное имя диалога — его заголовок: скринридер озвучивает название при открытии окна.
const titleId = useId()

const devicesStore = useDevicesStore()
const saving = ref(false)
const errorMessage = ref<string | null>(null)
const isEdit = computed(() => props.domain !== null)
// Запись могли изменить, пока форма открыта: вместо молчаливой перезаписи чужой правки пользователь получит вопрос.
const staleGuard = useStaleRecordGuard({ resource: 'vlan-domains', record: () => props.domain, close: () => emit('close') })

function emptyForm() {
  return { name: '', description: '', source_device_id: '', auto_sync: false }
}
const form = reactive(emptyForm())

const members = ref<VLANDomainDeviceLink[]>([])
const loadingMembers = ref(false)
// Состав домена загружен не целиком (потолок listAllResource). Участники добавляются и убираются отдельными запросами, поэтому
// сохранение формы ничего не стирает, но список «можно добавить» строится от состава: по неполному нельзя исключить повторное добавление.
const membersIncomplete = ref<{ loaded: number; total: number } | null>(null)
const addMemberDeviceId = ref('')
const memberBusyId = ref<string | null>(null)

const memberDeviceIds = computed(() => new Set(members.value.map((m) => m.physical_device_id)))
const availableToAdd = computed(() => devicesStore.all.filter((d) => !memberDeviceIds.value.has(d.id)))

function deviceLabel(d: Device): string {
  return d.system_name || d.serial_number
}
function memberDeviceLabel(deviceId: string): string {
  const d = devicesStore.all.find((x) => x.id === deviceId)
  return d ? deviceLabel(d) : deviceId
}

watch(
  () => props.domain,
  async (d) => {
    Object.assign(form, emptyForm())
    members.value = []
    membersIncomplete.value = null
    if (d) {
      form.name = d.name
      form.description = d.description ?? ''
      form.source_device_id = d.source_device_id ?? ''
      form.auto_sync = d.auto_sync
      loadingMembers.value = true
      try {
        const res = await listAllResource<VLANDomainDeviceLink>('vlan-domain-devices', { domain_id: d.id })
        members.value = res.items
        membersIncomplete.value = res.truncated ? { loaded: res.items.length, total: res.total } : null
      } catch (err) {
        errorMessage.value = err instanceof Error ? err.message : 'Не удалось загрузить состав домена'
      } finally {
        loadingMembers.value = false
      }
    }
  },
  { immediate: true },
)

async function addMember() {
  if (!props.domain || !addMemberDeviceId.value || membersIncomplete.value) return
  const deviceId = addMemberDeviceId.value
  try {
    const link = await api.post<VLANDomainDeviceLink>(`/vlan-domains/${props.domain.id}/members`, { physical_device_id: deviceId })
    members.value = [...members.value, link]
    addMemberDeviceId.value = ''
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : 'Не удалось добавить устройство в домен'
  }
}

async function removeMember(link: VLANDomainDeviceLink) {
  memberBusyId.value = link.id
  try {
    await deleteResource('vlan-domain-devices', link.id)
    members.value = members.value.filter((m) => m.id !== link.id)
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : 'Не удалось убрать устройство из домена'
  } finally {
    memberBusyId.value = null
  }
}

async function submit() {
  if (readOnly.value) return
  errorMessage.value = null
  if (!form.name.trim()) {
    errorMessage.value = 'Укажите наименование домена.'
    return
  }
  // Пункт 1 правки "домен VLAN": смена (или первое задание) устройства-источника — не безобидное
  // изменение поля, а действие с реальными последствиями для устройств домена (см. ниже) —
  // требует явного согласия пользователя, как и другие последствия такого рода в этом приложении
  // (напр. подтверждение удаления). Пустая строка (снятие источника) НЕ требует подтверждения —
  // сама по себе она ничего не перезаписывает, только отключает синхронизацию для домена.
  const sourceChanged = isEdit.value && form.source_device_id !== (props.domain!.source_device_id ?? '') && form.source_device_id !== ''
  if (sourceChanged) {
    const newSourceLabel = deviceLabel(devicesStore.all.find((d) => d.id === form.source_device_id)!)
    if (
      !confirm(`При смене устройства-источника на «${newSourceLabel}» все VLAN на устройствах домена будут перезаписаны на VLAN этого устройства. Продолжить?`)
    ) {
      return
    }
  }
  saving.value = true
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description || null,
      source_device_id: form.source_device_id || null,
      auto_sync: form.auto_sync,
    }
    if (isEdit.value) {
      if (!(await staleGuard.update(props.domain!.id, payload))) return
    } else {
      await createResource('vlan-domains', payload)
    }
    // Сама перезапись — это то, ради чего только что подтверждено предупреждение выше; без этого
    // вызова оно описывало бы последствие, которого на самом деле не происходит (см. docstring
    // sync_vlan_domain в api/vlan.py про replace=true).
    if (sourceChanged) {
      await staleGuard.afterSave(props.domain!.id, (id) => api.post(`/vlan-domains/${id}/sync`, { replace: true }))
    }
    emit('saved')
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : 'Не удалось сохранить VLAN-домен'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal @close="emit('close')">
    <div class="modal card" role="dialog" aria-modal="true" :aria-labelledby="titleId">
      <div class="modal-head">
        <h2 :id="titleId">{{ isEdit ? 'Редактировать VLAN-домен' : 'Добавить VLAN-домен' }}</h2>
        <button type="button" class="icon-btn" aria-label="Закрыть" @click="$emit('close')">
          <svg class="icon"><use href="/icons.svg#i-x" /></svg>
        </button>
      </div>

      <div v-if="errorMessage" class="form-error">
        <svg class="icon"><use href="/icons.svg#i-alert" /></svg>
        {{ errorMessage }}
      </div>

      <fieldset class="readonly-fieldset" :disabled="readOnly">
        <form class="form-grid" @submit.prevent="submit">
          <label class="field field-wide">
            <span>Наименование *</span>
            <input v-model.trim="form.name" type="text" required maxlength="255" />
          </label>

          <label class="field">
            <span>Устройство-источник</span>
            <select v-model="form.source_device_id">
              <option value="">— не задано (без синхронизации) —</option>
              <option v-for="d in devicesStore.all" :key="d.id" :value="d.id">{{ deviceLabel(d) }}</option>
            </select>
            <span v-if="isEdit" class="hint">Смена устройства-источника перезапишет VLAN на устройствах домена.</span>
          </label>

          <label class="field checkbox-field">
            <input v-model="form.auto_sync" type="checkbox" />
            <span>Автосинхронизация</span>
          </label>

          <label class="field field-wide">
            <span>Описание</span>
            <textarea v-model.trim="form.description" rows="2" maxlength="2000"></textarea>
          </label>

          <div v-if="isEdit" class="nested-editor field-wide">
            <div class="nested-head">
              <b>Устройства домена</b>
              <span class="hint">Все устройства домена получают набор VLAN устройства-источника при синхронизации.</span>
            </div>

            <p v-if="loadingMembers" class="loading-hint">Загрузка состава домена…</p>
            <template v-else>
              <DataLoadNotice
                v-if="membersIncomplete"
                kind="incomplete"
                what="устройств домена"
                :loaded="membersIncomplete.loaded"
                :total="membersIncomplete.total"
                hint="Добавление устройств отключено: по неполному списку нельзя исключить повторное добавление."
              />
              <div v-if="!members.length" class="empty">Устройства не добавлены</div>
              <div v-for="m in members" :key="m.id" class="member-row">
                <span>{{ memberDeviceLabel(m.physical_device_id) }}</span>
                <button type="button" class="icon-btn danger" :disabled="memberBusyId === m.id" aria-label="Убрать из домена" @click="removeMember(m)">
                  <svg class="icon"><use href="/icons.svg#i-trash" /></svg>
                </button>
              </div>
              <div class="add-member-row">
                <select v-model="addMemberDeviceId" :disabled="!!membersIncomplete">
                  <option value="">— выберите устройство —</option>
                  <option v-for="d in availableToAdd" :key="d.id" :value="d.id">{{ deviceLabel(d) }}</option>
                </select>
                <button type="button" class="btn btn-secondary" :disabled="!addMemberDeviceId || !!membersIncomplete" @click="addMember">
                  <svg class="icon"><use href="/icons.svg#i-plus" /></svg>
                  Добавить
                </button>
              </div>
            </template>
          </div>
          <p v-else class="loading-hint field-wide">Состав домена можно настроить после первого сохранения.</p>
        </form>
      </fieldset>

      <div class="modal-foot">
        <button type="button" class="btn btn-secondary" :disabled="saving" @click="$emit('close')">{{ readOnly ? 'Закрыть' : 'Отмена' }}</button>
        <button v-if="!readOnly" type="button" class="btn btn-primary" :disabled="saving" @click="submit">
          {{ saving ? 'Сохранение…' : isEdit ? 'Сохранить' : 'Добавить' }}
        </button>
      </div>
    </div>
  </BaseModal>
</template>

<style scoped>
.modal {
  width: 100%;
  max-width: 560px;
  padding: 20px 22px 18px;
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.modal-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  margin: 0;
}
.form-error {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--status-crit-soft, rgba(229, 72, 77, 0.12));
  color: var(--crit-ink);
  border-radius: var(--r-m);
  padding: 9px 12px;
  font-size: 12.5px;
  margin-bottom: 14px;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px 14px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 11.5px;
  color: var(--ink-muted);
}
.field-wide {
  grid-column: 1 / -1;
}
.field input,
.field select,
.field textarea {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--r-s);
  padding: 8px 9px;
  font-size: 13px;
  color: var(--ink);
  font-family: inherit;
  resize: vertical;
}
.checkbox-field {
  flex-direction: row;
  align-items: center;
  gap: 8px;
  margin-top: 16px;
}
.checkbox-field input {
  width: 15px;
  height: 15px;
  accent-color: var(--brand);
}
.checkbox-field span {
  color: var(--ink);
  font-size: 12.5px;
}
.loading-hint {
  font-size: 11.5px;
  color: var(--ink-muted);
  margin: 0;
}
.nested-editor {
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.nested-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.nested-head b {
  font-size: 12.5px;
}
.hint {
  font-size: 10.5px;
  color: var(--ink-muted);
}
.empty {
  font-size: 12px;
  color: var(--ink-muted);
  padding: 4px 0;
}
.member-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  color: var(--ink);
  padding: 4px 0;
}
.add-member-row {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 8px;
  margin-top: 4px;
}
.icon-btn.danger {
  color: var(--status-crit);
  border-color: transparent;
  background: transparent;
}
.icon-btn.danger:hover:not(:disabled) {
  background: var(--status-crit-soft, rgba(229, 72, 77, 0.12));
}

@media (max-width: 560px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
  .add-member-row {
    grid-template-columns: 1fr;
  }
}
</style>
