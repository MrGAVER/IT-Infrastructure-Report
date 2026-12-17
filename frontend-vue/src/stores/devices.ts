// Стор устройств для экрана "Инвентаризация физических устройств" (Лист 2).
//
// GET /api/v1/devices не поддерживает серверную фильтрацию/пагинацию (отдаёт всё
// сразу, см. backend/app/api/listings.py:list_devices), поэтому грузим один раз,
// дальше фильтруем/сортируем/пагинируем на клиенте. Это осознанный компромисс,
// адекватный для объёма реестра одной организации, а не публичного SaaS. Сохранение или удаление одного устройства вне стека
// обновляет только его запись (refreshAfterSave/refreshAfterDelete); полный reload() остаётся для стеков и операций над несколькими записями.
import { defineStore } from 'pinia'
import { api } from '../api/client'
import type { Device, DevicesResponse } from '../api/types'
import { useCatalogsStore } from './catalogs'
import { PAGE_SIZE_OPTIONS, isAllowedPageSize, loadPageSize, pageAfterSizeChange, savePageSize } from '../utils/pageSize'
import { sortNaturally } from '../utils/naturalSort'
import { createLatestRequest } from '../utils/latestRequest'

const LIST_ID = 'devices'

/** Пункт 2 правки "инвентаризация физических устройств": строка таблицы — либо одиночное
 * устройство, либо СВЁРНУТАЯ группа участников одного стека (см. groupedFiltered ниже). */
export type DeviceRow = { kind: 'device'; device: Device } | { kind: 'stack'; stackId: string; stackName: string; members: Device[] }

// Ответ на более ранний reload() не должен затереть более поздний (см. utils/latestRequest.ts).
const latest = createLatestRequest()

export const useDevicesStore = defineStore('devices', {
  state: () => ({
    all: [] as Device[],
    total: 0,
    loaded: false,
    loading: false,
    error: null as string | null,
    // фильтры
    search: '',
    buildingId: '' as string,
    deviceTypeId: '' as string,
    siemFilter: 'all' as 'all' | 'yes' | 'no',
    structuralUnitIds: [] as string[],
    page: 1,
    pageSize: loadPageSize(LIST_ID),
  }),
  getters: {
    filtered(state): Device[] {
      const catalogs = useCatalogsStore()
      let rows = state.all

      if (state.search.trim()) {
        const q = state.search.trim().toLowerCase()
        rows = rows.filter((d) =>
          [d.system_name, d.serial_number, d.management_ips, d.description].filter(Boolean).some((v) => String(v).toLowerCase().includes(q)),
        )
      }
      if (state.buildingId) {
        rows = rows.filter((d) => d.building_id === state.buildingId)
      }
      if (state.deviceTypeId) {
        rows = rows.filter((d) => d.device_type_id === state.deviceTypeId)
      }
      if (state.siemFilter !== 'all') {
        const want = state.siemFilter === 'yes'
        rows = rows.filter((d) => d.siem_enabled === want)
      }
      if (state.structuralUnitIds.length) {
        // Устройство относится к единице через своё здание (building.structural_unit_id).
        // Выбор родительской единицы включает все дочерние — тот же принцип
        // parent→child expansion, что в backend/app/reporting/.
        const wanted = new Set<string>()
        for (const id of state.structuralUnitIds) {
          for (const x of catalogs.unitAndDescendantIds(id)) wanted.add(x)
        }
        rows = rows.filter((d) => {
          const building = d.building_id ? catalogs.indexOf('buildings').get(d.building_id) : null
          const unitId = building?.structural_unit_id as string | undefined
          return unitId ? wanted.has(unitId) : false
        })
      }
      return rows
    },
    /** Участники одного стека схлопываются в ОДНУ строку 'stack' — в позиции первого попадания
     * в filtered (т.е. там, где стоял бы алфавитно самый ранний участник по system_name, раз
     * backend отдаёт /devices уже отсортированным им), остальные участники того же стека из
     * потока пропускаются (уже представлены через members). Одиночные устройства идут как
     * раньше, по одной строке 'device'. Пагинация (pageCount/pageItems ниже) считается ИМЕННО
     * по этим строкам, а не по числу "сырых" устройств: стек из 4 физических коммутаторов
     * занимает один пагинационный слот, а не четыре (см. п.2 правки "инвентаризация физических
     * устройств") — иначе часть страниц показывала бы заметно меньше 6 видимых строк только
     * потому, что крупный стек "съел" большую часть слотов на свёрнутый заголовок.
     */
    groupedFiltered(): DeviceRow[] {
      const rows: DeviceRow[] = []
      const seenStacks = new Set<string>()
      for (const d of this.filtered) {
        if (!d.stack_id) {
          rows.push({ kind: 'device', device: d })
          continue
        }
        if (seenStacks.has(d.stack_id)) continue
        seenStacks.add(d.stack_id)
        const members = this.filtered
          .filter((m: Device) => m.stack_id === d.stack_id)
          .sort((a: Device, b: Device) => (a.stack_position ?? 0) - (b.stack_position ?? 0))
        rows.push({ kind: 'stack', stackId: d.stack_id, stackName: d.stack_name ?? '', members })
      }
      return rows
    },
    pageSizeOptions(): number[] {
      return [...PAGE_SIZE_OPTIONS]
    },
    pageCount(): number {
      return Math.max(1, Math.ceil(this.groupedFiltered.length / this.pageSize))
    },
    pageItems(): DeviceRow[] {
      const start = (this.page - 1) * this.pageSize
      return this.groupedFiltered.slice(start, start + this.pageSize)
    },
  },
  actions: {
    async ensureLoaded() {
      await latest.ensure(this, () => this.reload())
    },
    async reload() {
      await latest.run(this, {
        fetch: () => api.get<DevicesResponse>('/devices'),
        apply: (res) => {
          // backend сортирует по строке («dev-12» раньше «dev-6»), поэтому порядок один раз приводится к естественному при записи —
          // не на каждое изменение фильтра. Устройства без системного имени, как и на сервере, идут первыми.
          this.all = sortNaturally(res.items, (d) => d.system_name, { emptyFirst: true })
          this.total = res.total
          this.loaded = true
        },
        errorMessage: 'Не удалось загрузить устройства',
      })
    },
    /** Применяет подтверждённое сервером изменение одной записи к уже показанному списку, не перезагружая весь реестр.
     * Порядок — естественный по system_name, как после reload(). Загрузка, начатая ДО изменения, принесла бы снимок без него и
     * откатила бы запись, поэтому она отбрасывается (latest.invalidate) и, если шла, запускается заново. */
    upsert(device: Device) {
      const wasLoading = latest.invalidate(this)
      const exists = this.all.some((d) => d.id === device.id)
      const next = exists ? this.all.map((d) => (d.id === device.id ? device : d)) : [...this.all, device]
      this.all = sortNaturally(next, (d) => d.system_name, { emptyFirst: true })
      this.total = this.all.length
      if (wasLoading) void this.reload()
    },
    /** Убирает запись, удалённую на сервере (то же правило, что у upsert); текущая страница не выходит за последнюю. */
    remove(id: string) {
      const wasLoading = latest.invalidate(this)
      this.all = this.all.filter((d) => d.id !== id)
      this.total = this.all.length
      this.page = Math.min(this.page, this.pageCount)
      if (wasLoading) void this.reload()
    },
    /** Перечитывает ОДНО устройство и применяет его. GET /devices/{id} отдаёт ту же обогащённую запись, что и список (IP управления,
     * встроенная ОС, VLAN, стек); общий GET /resources/devices/{id} — только колонки таблицы, и строка после сохранения теряла бы эти поля.
     * `false` — перечитать не удалось (сеть, 404): вызывающий откатывается на полный reload(), чтобы список не остался устаревшим. */
    async refreshOne(id: string): Promise<boolean> {
      try {
        this.upsert(await api.get<Device>(`/devices/${encodeURIComponent(id)}`))
        return true
      } catch {
        return false
      }
    },
    /** Обновляет список после сохранения устройства формой. Устройство вне стека — точечно (перечитывается только оно); участник
     * стека — полной перезагрузкой: VLAN стека применяются ко всем его участникам, и у соседей меняются vlan_summary и прочее.
     * Ответ на сам POST/PUT для точечного обновления не годится: после него форма ещё сохраняет ПО, VLAN и порты (useDeviceSave). */
    async refreshAfterSave(saved: Device): Promise<void> {
      if (saved.stack_id || !(await this.refreshOne(saved.id))) await this.reload()
    },
    /** Обновляет список после удаления устройства: вне стека — точечно, участник стека — полной перезагрузкой (у стека меняется состав). */
    async refreshAfterDelete(deleted: Device): Promise<void> {
      if (deleted.stack_id) await this.reload()
      else this.remove(deleted.id)
    },
    setPage(p: number) {
      this.page = Math.min(Math.max(1, p), this.pageCount)
    },
    /** Смена количества строк на странице: остаёмся на странице с тем же первым видимым
     * элементом, выбор запоминается для этого списка. Недопустимое значение игнорируется. */
    setPageSize(size: number) {
      if (size === this.pageSize || !isAllowedPageSize(size)) return
      this.page = pageAfterSizeChange(this.page, this.pageSize, size)
      this.pageSize = size
      savePageSize(LIST_ID, size)
    },
    resetPageOnFilterChange() {
      this.page = 1
    },
    /** Снимает поиск и все фильтры (кнопка «Сбросить фильтры» в пустой таблице). */
    resetFilters() {
      this.search = ''
      this.buildingId = ''
      this.deviceTypeId = ''
      this.siemFilter = 'all'
      this.structuralUnitIds = []
      this.page = 1
    },
  },
})
