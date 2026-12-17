<script setup lang="ts">
// Пометка «Не привязана» в списках ВМ, контейнеров и ИС: у записи не указано, где она размещена. Цвет «внимание» даёт общий .status.off.
withDefaults(defineProps<{ label?: string; title?: string }>(), { label: 'Не привязана', title: 'Размещение не указано: запись отмечена в проверке данных' })
</script>

<template>
  <span class="status off" :title="title"><span class="status-dot"></span>{{ label }}</span>
</template>
