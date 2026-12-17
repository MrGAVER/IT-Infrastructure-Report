// Стор для экрана "Виртуальные машины" (Лист 4).
// GET /api/v1/vms -> {items,total}, как /devices (см. api/types/workloads.ts:VMsResponse).
import { defineStore } from 'pinia'
import { api } from '../api/client'
import type { VirtualMachine, VMsResponse } from '../api/types'
import { PAGE_SIZE_OPTIONS, isAllowedPageSize, loadPageSize, pageAfterSizeChange, savePageSize } from '../utils/pageSize'
import { createLatestRequest } from '../utils/latestRequest'
import { isUnboundVM } from '../utils/unbound'

const LIST_ID = 'vms'

// Ответ на более ранний reload() не должен затереть более поздний (см. utils/latestRequest.ts).
const latest = createLatestRequest()

export const useVMsStore = defineStore('vms', {
  state: () => ({
    all: [] as VirtualMachine[],
    total: 0,
    loaded: false,
    loading: false,
    error: null as string | null,
    search: '',
    /** Только ВМ без хоста («отвязанные»). */
    unboundOnly: false,
    page: 1,
    pageSize: loadPageSize(LIST_ID),
  }),
  getters: {
    filtered(state): VirtualMachine[] {
      const rows = state.unboundOnly ? state.all.filter(isUnboundVM) : state.all
      if (!state.search.trim()) return rows
      const q = state.search.trim().toLowerCase()
      return rows.filter((vm) => [vm.name, vm.purpose, vm.description].filter(Boolean).some((v) => String(v).toLowerCase().includes(q)))
    },
    pageSizeOptions(): number[] {
      return [...PAGE_SIZE_OPTIONS]
    },
    pageCount(): number {
      return Math.max(1, Math.ceil(this.filtered.length / this.pageSize))
    },
    pageItems(): VirtualMachine[] {
      const start = (this.page - 1) * this.pageSize
      return this.filtered.slice(start, start + this.pageSize)
    },
  },
  actions: {
    async ensureLoaded() {
      await latest.ensure(this, () => this.reload())
    },
    async reload() {
      await latest.run(this, {
        fetch: () => api.get<VMsResponse>('/vms'),
        apply: (res) => {
          this.all = res.items
          this.total = res.total
          this.loaded = true
        },
        errorMessage: 'Не удалось загрузить виртуальные машины',
      })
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
    /** Снимает поиск и фильтр отвязанных (кнопка «Сбросить фильтры» в пустой таблице). */
    resetFilters() {
      this.search = ''
      this.unboundOnly = false
      this.page = 1
    },
  },
})
