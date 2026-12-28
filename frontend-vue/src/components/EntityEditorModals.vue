<script setup lang="ts">
// Формы объектов реестра, открытые по названию (useFindingEditor): общие для «Проверки данных» и окна использования справочника.
import type { useFindingEditor } from '../composables/useFindingEditor'
import ConnectionFormModal from './ConnectionFormModal.vue'
import ContainerFormModal from './ContainerFormModal.vue'
import DeviceFormModal from './DeviceFormModal.vue'
import InformationSystemFormModal from './InformationSystemFormModal.vue'
import VMFormModal from './VMFormModal.vue'

defineProps<{ editor: ReturnType<typeof useFindingEditor> }>()
</script>

<template>
  <DeviceFormModal
    v-if="editor.device.value"
    :device="editor.device.value"
    :focus-port-id="editor.portId.value"
    @close="editor.close()"
    @saved="editor.saved('physical_device')"
  />
  <VMFormModal v-if="editor.vm.value" :vm="editor.vm.value" @close="editor.close()" @saved="editor.saved('virtual_machine')" />
  <ContainerFormModal v-if="editor.container.value" :container="editor.container.value" @close="editor.close()" @saved="editor.saved('container')" />
  <ConnectionFormModal v-if="editor.connection.value" :connection="editor.connection.value" @close="editor.close()" @saved="editor.saved('connection')" />
  <InformationSystemFormModal v-if="editor.system.value" :system="editor.system.value" @close="editor.close()" @saved="editor.saved('information_system')" />
</template>
