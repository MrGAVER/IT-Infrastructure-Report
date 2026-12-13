<script setup lang="ts">
// Регламентный отчёт (Листы 1-4) — ключевая функция приложения (см. Общее описание
// приложения). Здесь только вызов уже существующей серверной генерации с фильтрами;
// шаблоны конструктора произвольных отчётов управляются на отдельном экране
// (см. ReportTemplatesView.vue); их содержимое правят визуальные редакторы ReportGridEditorView.vue
// (Excel) и ReportDocxEditorView.vue (Word).
import { onMounted, ref } from 'vue'
import { useInformationSystemsStore } from '../stores/informationSystems'
import { useCatalogsStore } from '../stores/catalogs'
import { useAuthStore } from '../stores/auth'
import { generateInventoryReport, generateStructuralAppendixReport, generateAuditLogReport, downloadReport } from '../api/reports'
import { useToast } from '../composables/useToast'
import StructuralUnitTree from '../components/StructuralUnitTree.vue'

const systems = useInformationSystemsStore()
const catalogs = useCatalogsStore()
const auth = useAuthStore()
const { notify, notifyError } = useToast()

onMounted(async () => {
  await Promise.all([systems.ensureLoaded(), catalogs.ensureLoaded()])
})

const selectedIS = ref('')
const selectedUnitIds = ref<string[]>([])
const inventoryLoading = ref(false)

function toggleUnit(id: string) {
  const idx = selectedUnitIds.value.indexOf(id)
  if (idx === -1) selectedUnitIds.value.push(id)
  else selectedUnitIds.value.splice(idx, 1)
}

async function runInventoryReport() {
  inventoryLoading.value = true
  try {
    const result = await generateInventoryReport(selectedIS.value || null, selectedUnitIds.value)
    await downloadReport(result)
    notify(`Отчёт сформирован: ${result.file_name}`, 'success')
  } catch (err) {
    notifyError(err)
  } finally {
    inventoryLoading.value = false
  }
}

// Короткое имя ИС по умолчанию — как в образце приложения («ЕАИС ТО»); то же значение по умолчанию на сервере
// (structural_appendix_docx.DEFAULT_IS_NAME). Ведущее «ЕАИС»/«ИС» сервер в заголовках не дублирует.
const appendixIsName = ref('ЕАИС ТО')
const appendixUnitIds = ref<string[]>([])
// Обратные подключения в таблице линий связи (как в Excel-отчёте): по умолчанию выключено — документ прежний.
const appendixReverseLinks = ref(false)
const appendixLoading = ref(false)

function toggleAppendixUnit(id: string) {
  const idx = appendixUnitIds.value.indexOf(id)
  if (idx === -1) appendixUnitIds.value.push(id)
  else appendixUnitIds.value.splice(idx, 1)
}

async function runStructuralAppendix() {
  appendixLoading.value = true
  try {
    const result = await generateStructuralAppendixReport(appendixIsName.value.trim(), appendixUnitIds.value, appendixReverseLinks.value)
    await downloadReport(result)
    notify(`Приложение сформировано: ${result.file_name}`, 'success')
  } catch (err) {
    notifyError(err)
  } finally {
    appendixLoading.value = false
  }
}

const dateFrom = ref('')
const dateTo = ref('')
const auditLoading = ref(false)

async function runAuditLogReport() {
  auditLoading.value = true
  try {
    const result = await generateAuditLogReport(dateFrom.value || null, dateTo.value || null)
    await downloadReport(result)
    notify(`Выгрузка журнала аудита сформирована: ${result.file_name}`, 'success')
  } catch (err) {
    notifyError(err)
  } finally {
    auditLoading.value = false
  }
}
</script>

<template>
  <div class="reports-view">
    <section class="card report-card">
      <div class="report-head">
        <h2>Регламентный отчёт</h2>
        <p>Excel, 4 листа: информационные системы, инвентаризация устройств, подключения, виртуальные машины.</p>
      </div>

      <div class="filters">
        <label class="field">
          <span>Ограничить одной информационной системой</span>
          <select v-model="selectedIS">
            <option value="">— все ИС —</option>
            <option v-for="s in systems.all" :key="s.id" :value="s.id">{{ s.name }}</option>
          </select>
        </label>

        <details class="tree-pop">
          <summary class="fbtn">
            <svg class="icon"><use href="/icons.svg#i-sitemap" /></svg>
            Ограничить структурными единицами
            <span v-if="selectedUnitIds.length" class="count-badge">{{ selectedUnitIds.length }}</span>
            <svg class="icon"><use href="/icons.svg#i-chevd" /></svg>
          </summary>
          <div class="tree-panel">
            <p v-if="!catalogs.structuralUnitTree.length" class="empty-hint">Структурные единицы ещё не заведены в справочнике.</p>
            <StructuralUnitTree v-else :nodes="catalogs.structuralUnitTree" :selected="selectedUnitIds" @toggle="toggleUnit" />
          </div>
        </details>
      </div>

      <p class="scope-note">Без фильтров отчёт включает весь реестр — как при нажатии «Сформировать» без ограничений в текущем интерфейсе.</p>

      <button class="btn btn-primary" :disabled="inventoryLoading" @click="runInventoryReport">
        <svg class="icon"><use href="/icons.svg#i-download" /></svg>
        {{ inventoryLoading ? 'Формирование…' : 'Сформировать и скачать' }}
      </button>
    </section>

    <section class="card report-card">
      <div class="report-head">
        <h2>Приложение к структурной схеме</h2>
        <p>Word, 3 таблицы: назначение линий связи, перечень VLAN, перечень телекоммуникационного оборудования.</p>
      </div>

      <div class="filters">
        <label class="field">
          <span>Короткое имя ИС (в заголовках: «ЕАИС …», «ИС …»)</span>
          <input v-model="appendixIsName" type="text" maxlength="100" placeholder="ЕАИС ТО" />
        </label>

        <details class="tree-pop">
          <summary class="fbtn">
            <svg class="icon"><use href="/icons.svg#i-sitemap" /></svg>
            Ограничить структурными единицами
            <span v-if="appendixUnitIds.length" class="count-badge">{{ appendixUnitIds.length }}</span>
            <svg class="icon"><use href="/icons.svg#i-chevd" /></svg>
          </summary>
          <div class="tree-panel">
            <p v-if="!catalogs.structuralUnitTree.length" class="empty-hint">Структурные единицы ещё не заведены в справочнике.</p>
            <StructuralUnitTree v-else :nodes="catalogs.structuralUnitTree" :selected="appendixUnitIds" @toggle="toggleAppendixUnit" />
          </div>
        </details>
      </div>

      <label class="checkbox-field">
        <input v-model="appendixReverseLinks" type="checkbox" data-testid="appendix-reverse-links" />
        <span>Добавить обратные подключения</span>
      </label>
      <p class="scope-note">После каждой линии связи добавляется строка от второго конца (как в Excel-отчёте); назначение у неё — по роли порта этой строки.</p>

      <button class="btn btn-primary" :disabled="appendixLoading || !appendixIsName.trim()" @click="runStructuralAppendix">
        <svg class="icon"><use href="/icons.svg#i-download" /></svg>
        {{ appendixLoading ? 'Формирование…' : 'Сформировать и скачать' }}
      </button>
    </section>

    <section v-if="auth.canViewAuditLog" class="card report-card" data-report="audit-log">
      <div class="report-head">
        <h2>Журнал аудита</h2>
        <p>Excel-выгрузка изменений реестра за период.</p>
      </div>

      <div class="filters">
        <label class="field">
          <span>С даты</span>
          <input v-model="dateFrom" type="date" />
        </label>
        <label class="field">
          <span>По дату</span>
          <input v-model="dateTo" type="date" />
        </label>
      </div>

      <button class="btn btn-primary" :disabled="auditLoading" @click="runAuditLogReport">
        <svg class="icon"><use href="/icons.svg#i-download" /></svg>
        {{ auditLoading ? 'Формирование…' : 'Сформировать и скачать' }}
      </button>
    </section>

    <p class="builder-note">
      Шаблоны конструктора произвольных отчётов создаются, редактируются (включая визуальную раскладку листов и полей) и удаляются на отдельном экране —
      <router-link to="/report-templates">Шаблоны отчётов</router-link>.
    </p>
  </div>
</template>

<style scoped>
.reports-view {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 620px;
}
.report-card {
  padding: 20px 22px;
}
.report-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  margin: 0 0 4px;
}
.report-head p {
  font-size: 12px;
  color: var(--ink-muted);
  margin: 0 0 16px;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
  margin-bottom: 12px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 11.5px;
  color: var(--ink-muted);
  flex: 1;
  min-width: 200px;
}
.field select,
.field input {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--r-s);
  padding: 8px 9px;
  font-size: 13px;
  color: var(--ink);
  font-family: inherit;
}
.fbtn {
  display: flex;
  align-items: center;
  gap: 6px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  padding: 8px 11px;
  font-size: 12px;
  color: var(--ink);
  font-weight: 500;
  cursor: pointer;
  list-style: none;
  height: 38px;
}
.fbtn::-webkit-details-marker {
  display: none;
}
.count-badge {
  background: var(--brand);
  color: #05161c;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
}
.tree-pop {
  position: relative;
}
.tree-panel {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: var(--z-raised);
  width: 280px;
  max-height: 300px;
  overflow: auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--r-m);
  padding: 10px 12px;
  box-shadow: 0 12px 28px -10px rgba(0, 0, 0, 0.5);
}
.checkbox-field {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  cursor: pointer;
}
.checkbox-field input {
  accent-color: var(--brand);
  width: 15px;
  height: 15px;
}
.checkbox-field span {
  color: var(--ink);
  font-size: 12.5px;
}
.empty-hint {
  font-size: 12px;
  color: var(--ink-muted);
  margin: 0;
}
.scope-note {
  font-size: 11px;
  color: var(--ink-muted);
  margin: 0 0 14px;
}
.builder-note {
  font-size: 11.5px;
  color: var(--ink-muted);
  text-align: center;
  margin-top: 4px;
}
.builder-note code {
  font-family: var(--font-mono);
}
.builder-note a {
  color: var(--brand);
  font-weight: 600;
}
</style>
