// Диаграмма топологии сети — контракт узла/ребра и API-эндпоинты раздела 4.4/7 ТЗ
// (backend/app/api/diagrams.py, backend/app/services/diagram_graph.py). Типы зафиксированы по
// ТЗ независимо от того, готов ли в моменте бэкенд (см. раздел 12 ТЗ, "Точка 1 (старт)").
import { withBase } from '../appBase'
import { api, apiErrorFromResponse } from './client'

export type DiagramGroupBy = 'structural_unit' | 'vlan' | 'building' | 'device_category'

export const GROUP_BY_OPTIONS: { value: DiagramGroupBy; label: string }[] = [
  { value: 'structural_unit', label: 'По структурной единице' },
  { value: 'vlan', label: 'По VLAN' },
  { value: 'building', label: 'По зданию' },
  { value: 'device_category', label: 'По категории устройства' },
]

/**
 * Границы порога сворачивания узлов в группу. Верхняя — контракт с backend (MAX_COLLAPSE_THRESHOLD в api/diagram_schemas.py): заведомо
 * больше предела раскладки (5000 узлов) и помещается в INTEGER и SQLite, и PostgreSQL. Больше — сервер ответит 422,
 * поэтому форма не даёт такое значение отправить.
 */
export const MIN_COLLAPSE_THRESHOLD = 1
export const MAX_COLLAPSE_THRESHOLD = 1_000_000

/** Целое число в допустимых границах; пустое поле (v-model.number отдаёт '') и дроби не проходят. */
export function isValidCollapseThreshold(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= MIN_COLLAPSE_THRESHOLD && value <= MAX_COLLAPSE_THRESHOLD
}

export type DiagramIconShape = 'server' | 'switch' | 'switch_l2' | 'switch_l3' | 'router' | 'firewall' | 'workstation' | 'peripheral' | 'generic'

export interface DiagramIconGenerated {
  mode: 'generated'
  shape: DiagramIconShape
  color: string
  // Путь SVG-глифа формы (viewBox "0 0 12 11"). Единственный источник — backend/app/services/diagram_icons.py:SHAPE_GLYPHS:
  // так один и тот же путь рисуют и канвас, и .svg/.drawio-экспортёры.
  glyph: string
  port_ticks?: number
  port_overflow?: number
  manufacturer_label: string
  model_label: string
}

export interface DiagramIconCustom {
  mode: 'custom'
  svg_markup: string
}

export type DiagramNodeIcon = DiagramIconGenerated | DiagramIconCustom

export interface DiagramIpAddress {
  address: string
  purpose: string | null
  is_management: boolean
}

interface DiagramNodeBase {
  id: string
  x: number
  y: number
}

export interface DiagramDeviceNode extends DiagramNodeBase {
  type: 'device'
  label: string
  serial_number: string
  system_name: string | null
  category_id: string | null
  manufacturer: string | null
  model: string | null
  ip_addresses: DiagramIpAddress[]
  icon: DiagramNodeIcon
}

export interface DiagramGroupNode extends DiagramNodeBase {
  type: 'group'
  label: string
  device_count: number
}

export type DiagramNode = DiagramDeviceNode | DiagramGroupNode

export interface DiagramInterfaceRef {
  id: string
  name: string
  /** Порядковая позиция среди интерфейсов устройства — присутствует, когда этот конец ребра
   * отрисован как узел устройства со сгенерированным (не custom) значком, в пределах первых 32
   * портов (см. backend/app/services/diagram_icons.py:MAX_PORT_TICKS). Отсутствует, если конец
   * ребра свёрнут в узел-группу (у него нет своих засечек порта) или значок узла — custom SVG.
   * Используется для анкеринга ребра к конкретной засечке порта на канвасе. */
  port_index?: number
}

export interface DiagramVlanRef {
  id: string
  vlan_id: number
  name: string
}

export interface DiagramEdge {
  id: string
  source_node_id: string
  source_interface: DiagramInterfaceRef | null
  target_node_id: string
  target_interface: DiagramInterfaceRef | null
  connection_type: string | null
  is_active: boolean
  /** Все известные концы подключения — порты в режиме trunk (backend: diagram_graph._is_trunk_connection). */
  is_trunk: boolean
  vlans: DiagramVlanRef[]
}

export interface DiagramViewport {
  zoom: number
  pan_x: number
  pan_y: number
}

export interface SavedDiagramSummary {
  id: string
  name: string
  description: string | null
  scope_filter: Record<string, unknown>
  group_by: DiagramGroupBy
  collapse_threshold: number
  last_export_format: DiagramExportFormat | null
  created_at: string | null
  updated_at: string | null
}

export interface SavedDiagramDetail extends SavedDiagramSummary {
  nodes: DiagramNode[]
  edges: DiagramEdge[]
  viewport: DiagramViewport | null
}

export interface CreateDiagramPayload {
  name: string
  description?: string | null
  scope_filter?: Record<string, unknown>
  group_by?: DiagramGroupBy
  collapse_threshold?: number
}

export interface NodePositions {
  [nodeId: string]: { x: number; y: number }
}

export interface UpdateLayoutPayload {
  node_positions: NodePositions
  viewport?: DiagramViewport
}

export interface GroupStateResult {
  group_key: string
  is_collapsed: boolean
  device_count: number
  custom_threshold: number | null
}

export type DiagramExportFormat = 'drawio' | 'vsdx' | 'svg'

export function listDiagrams() {
  return api.get<SavedDiagramSummary[]>('/diagrams')
}

export function createDiagram(payload: CreateDiagramPayload) {
  return api.post<SavedDiagramSummary>('/diagrams', payload)
}

export function getDiagram(id: string) {
  return api.get<SavedDiagramDetail>(`/diagrams/${id}`)
}

export function updateDiagramLayout(id: string, payload: UpdateLayoutPayload) {
  return api.put<{ status: string }>(`/diagrams/${id}/layout`, payload)
}

export function renameDiagram(id: string, name: string) {
  return api.put<SavedDiagramSummary>(`/diagrams/${id}/rename`, { name })
}

export function updateGroupState(id: string, groupKey: string, payload: { is_collapsed?: boolean; custom_threshold?: number | null }) {
  return api.put<GroupStateResult>(`/diagrams/${id}/groups/${encodeURIComponent(groupKey)}`, payload)
}

export function regenerateDiagram(id: string) {
  return api.post<SavedDiagramDetail>(`/diagrams/${id}/regenerate`, {})
}

export function duplicateDiagram(id: string) {
  return api.post<SavedDiagramSummary>(`/diagrams/${id}/duplicate`, {})
}

export function deleteDiagram(id: string) {
  return api.delete<{ status: string }>(`/diagrams/${id}`)
}

/**
 * Скачивание файла экспорта — НЕ через api.get() (тот всегда делает res.json()) и НЕ через
 * простую навигацию `<a href>` (как /reports/download в reports.ts): fetch() даёт разобрать ошибку сервера
 * (403/503 с текстом из `{detail}`) и вернуть пользователя на экран входа при 401, а навигация показала бы
 * браузерную страницу «файл недоступен». Сессия идёт HttpOnly-cookie, которую браузер прикладывает сам.
 */
export async function exportDiagram(id: string, format: DiagramExportFormat): Promise<{ blob: Blob; filename: string }> {
  const res = await fetch(withBase(`/api/v1/diagrams/${id}/export?format=${format}`)) // сессия — в HttpOnly-cookie
  // Текст ошибки берётся из JSON-тела `{detail}` (в том числе 503 «Сервер занят…» с Retry-After при ограничении тяжёлых экспортов),
  // а не выводится сырым телом ответа: `apiErrorFromResponse` — тот же разбор, что у `request()`.
  if (!res.ok) throw await apiErrorFromResponse(res)
  const filename = filenameFromDisposition(res.headers.get('Content-Disposition') ?? '', `diagram.${format}`)
  return { blob: await res.blob(), filename }
}

/**
 * Запоминает формат последнего экспорта (основной формат сплит-кнопки). Отдельный PUT, а не побочный эффект GET .../export: безопасный
 * метод ничего не пишет, а запись проходит проверку роли и защиту от CSRF. Для роли viewer сервер отвечает 403 — формат у него не
 * запоминается, на скачивание файла это не влияет.
 */
export function rememberExportFormat(id: string, format: DiagramExportFormat) {
  return api.put<{ status: string }>(`/diagrams/${id}/last-export-format`, { format })
}

/**
 * Имя файла из заголовка Content-Disposition: сначала `filename*` (RFC 6266 / RFC 8187, UTF-8 в %-кодировке), затем ASCII-вариант `filename="…"`.
 *
 * Зачем два варианта: сервер (backend/app/api/diagrams.py) отдаёт оба. В ASCII-запасном каждая кириллическая буква заменена на «_»
 * («Диаграмма_сети_ЦОД.vsdx» → «__________________.vsdx»), и разные диаграммы становятся неразличимы; настоящее название лежит только в `filename*`.
 * Разделители пути (`/`, `\`) в декодированном имени заменяются на «_»: это часть названия диаграммы, а не путь, и в имени файла им не место.
 * Битая %-последовательность (`URIError` при декодировании) не ошибка запроса: файл всё равно скачивается, под ASCII-именем.
 *
 * @param disposition значение заголовка (пустая строка, если заголовка нет)
 * @param fallback имя, если в заголовке нет ни одного пригодного
 *
 * @example
 *   filenameFromDisposition(`attachment; filename="____.svg"; filename*=UTF-8''%D0%94.svg`, 'diagram.svg') // 'Д.svg'
 */
export function filenameFromDisposition(disposition: string, fallback: string): string {
  // `UTF-8'<язык>'<значение>`: язык по RFC 8187 необязателен и на практике пуст, но допустим.
  const utf8 = disposition.match(/filename\*\s*=\s*UTF-8'[^']*'([^;]+)/i)
  if (utf8) {
    try {
      const decoded = decodeURIComponent(utf8[1].trim()).replace(/[\\/]/g, '_')
      if (decoded) return decoded
    } catch {
      // Битая %-последовательность: используем ASCII-вариант ниже.
    }
  }
  // Не совпадёт с `filename*=`: между «filename» и «=» стоит «*».
  return disposition.match(/filename\s*=\s*"([^"]+)"/i)?.[1] ?? fallback
}
