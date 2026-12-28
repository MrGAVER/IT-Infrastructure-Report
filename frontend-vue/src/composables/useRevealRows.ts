// Раскрытие строк таблицы портов по внешнему поводу: предупреждение о подинтерфейсах на снятом VLAN и переход к порту
// из окна использования справочника. Остальные раскрытые строки не сворачиваются.
import { nextTick, type Ref } from 'vue'
import type { InterfaceDraftRow } from '../api/types'
import { staleSubinterfaces } from '../utils/subinterfaces'

export function useRevealRows(deps: {
  root: Ref<HTMLElement | null>
  rows: () => InterfaceDraftRow[]
  allowedVlanIds: () => Set<string>
  expandedIndices: Ref<Set<number>>
}) {
  /** Раскрывает строки и прокручивает к цели (она ищется уже после перерисовки). Возвращает число раскрытых строк. */
  async function reveal(indices: number[], target: (root: HTMLElement) => Element | null | undefined): Promise<number> {
    if (!indices.length) return 0
    deps.expandedIndices.value = new Set([...deps.expandedIndices.value, ...indices])
    await nextTick()
    const root = deps.root.value
    if (root) target(root)?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    return indices.length
  }

  function revealStaleSubinterfaces() {
    const indices = deps.rows().flatMap((row, i) => (staleSubinterfaces(row.subinterfaces, deps.allowedVlanIds()).length ? [i] : []))
    return reveal(indices, (root) => root.querySelector('.sub-warn'))
  }

  function revealPort(portId: string) {
    const index = deps.rows().findIndex((row) => row.id === portId)
    // Строка порта — по порядку среди .iface-row: порядок в таблице тот же, что в списке.
    // Если переходят к подинтерфейсу, его строка (внутри раскрытого порта) важнее строки самого порта.
    return reveal(index < 0 ? [] : [index], (root) => root.querySelector('.sub-row.is-focus') ?? root.querySelectorAll('.iface-row')[index])
  }

  return { revealStaleSubinterfaces, revealPort }
}
