import { APP_BASE } from '../appBase'
import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { usePreferencesStore } from '../stores/preferences'
import { safeRedirect } from '../utils/safeRedirect'

declare module 'vue-router' {
  interface RouteMeta {
    /** Маршрут доступен только тем, кто может менять данные (authStore.canWrite): редакторы шаблонов отчётов. */
    requiresWrite?: boolean
    /** Маршрут доступен тому, кто видит журнал аудита (authStore.canViewAuditLog): сервер отвечает остальным 403. */
    requiresAuditAccess?: boolean
  }
}

// Экспортируется ради тестов: проверка, что ссылки дашборда ведут на существующие маршруты, строит тестовый
// роутер из этой же таблицы (без гарда ниже и без загрузки самих экранов).
export const routes = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue') },
  { path: '/', redirect: '/dashboard' },
  {
    path: '/dashboard',
    name: 'dashboard',
    component: () => import('../views/DashboardView.vue'),
  },
  {
    path: '/information-systems',
    name: 'information-systems',
    component: () => import('../views/InformationSystemsView.vue'),
  },
  {
    path: '/devices',
    name: 'devices',
    component: () => import('../views/DevicesView.vue'),
  },
  {
    path: '/device-stacks',
    name: 'device-stacks',
    component: () => import('../views/DeviceStacksView.vue'),
  },
  {
    path: '/connections',
    name: 'connections',
    component: () => import('../views/ConnectionsView.vue'),
  },
  {
    path: '/vms',
    name: 'vms',
    component: () => import('../views/VMsView.vue'),
  },
  {
    path: '/containers',
    name: 'containers',
    component: () => import('../views/ContainersView.vue'),
  },
  {
    path: '/vlans',
    name: 'vlans',
    component: () => import('../views/VLANsView.vue'),
  },
  {
    path: '/buildings',
    name: 'buildings',
    component: () => import('../views/BuildingsView.vue'),
  },
  {
    path: '/structural-units',
    name: 'structural-units',
    component: () => import('../views/StructuralUnitsView.vue'),
  },
  {
    path: '/other-catalogs',
    name: 'other-catalogs',
    component: () => import('../views/OtherCatalogsView.vue'),
    // ?catalog=<ключ справочника> открывает экран сразу на нужном справочнике (так дашборд ведёт на
    // «Программные активы»). Сам экран не знает про роутер — получает значение пропом и сам отбрасывает неизвестное.
    props: (route: RouteLocationNormalized) => ({ catalog: typeof route.query.catalog === 'string' ? route.query.catalog : undefined }),
  },
  {
    path: '/reports',
    name: 'reports',
    component: () => import('../views/ReportsView.vue'),
  },
  {
    path: '/report-templates',
    name: 'report-templates',
    component: () => import('../views/ReportTemplatesView.vue'),
  },
  {
    path: '/report-templates/:id/editor',
    name: 'report-template-editor',
    component: () => import('../views/ReportGridEditorView.vue'),
    meta: { requiresWrite: true },
  },
  {
    path: '/report-templates/:id/editor-docx',
    name: 'report-template-editor-docx',
    component: () => import('../views/ReportDocxEditorView.vue'),
    meta: { requiresWrite: true },
  },
  {
    path: '/diagrams',
    name: 'diagrams',
    component: () => import('../views/DiagramListView.vue'),
  },
  {
    path: '/diagrams/:id',
    name: 'diagram-detail',
    component: () => import('../views/DiagramView.vue'),
  },
  {
    path: '/consistency',
    name: 'consistency',
    component: () => import('../views/ConsistencyView.vue'),
  },
  {
    path: '/port-sync-rules',
    name: 'port-sync-rules',
    component: () => import('../views/PortSyncRulesView.vue'),
  },
  {
    path: '/audit-log',
    name: 'audit-log',
    component: () => import('../views/AuditLogView.vue'),
    meta: { requiresAuditAccess: true },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('../views/SettingsView.vue'),
  },
]

export const router = createRouter({
  history: createWebHistory(APP_BASE),
  routes,
})

// Единая точка контроля доступа на клиенте — не замена серверной проверке (middleware в
// backend/app/services/auth/gate.py по-прежнему решает, что реально можно прочитать/изменить), а
// UX-уровень: не показывать защищённые экраны, если сессии нет, и не показывать форму входа
// тому, кто уже вошёл (или если тумблер вообще выключен — однопользовательский режим).
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.initialized) await auth.init()
  const preferences = usePreferencesStore()

  if (auth.needsLogin) {
    // Нет сессии — чужие настройки не показываем (экран входа рисуется на умолчаниях).
    preferences.reset()
    if (to.name === 'login') return true
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  // Настройки интерфейса дожидаемся до первой отрисовки маршрута — иначе списки создали бы свои сторы с
  // умолчаниями. Название организации всегда серверное; личные настройки (тема, размеры страниц, порог
  // сворачивания) — серверные с учётной записью и браузерные без аутентификации (userId = null). load() не
  // бросает и повторно для того же пользователя ничего не делает, поэтому на остальных навигациях это просто проверка.
  await preferences.load({ userId: auth.enabled ? (auth.user?.id ?? null) : null, canWriteGlobal: !auth.enabled || auth.isAdmin })
  if (to.name === 'login') {
    return safeRedirect(to.query.redirect)
  }
  // Редакторы шаблонов сохраняют изменения через запись — роли «только чтение» там нечего делать (сервер всё равно ответил бы
  // 403). Формирование отчёта по шаблону viewer'у доступно, поэтому его уводим на список шаблонов, а не на дашборд.
  if (to.meta.requiresWrite && !auth.canWrite) return { name: 'report-templates' }
  if (to.meta.requiresAuditAccess && !auth.canViewAuditLog) return { name: 'dashboard' }
  return true
})
