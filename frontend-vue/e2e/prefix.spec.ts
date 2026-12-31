import { expect, type APIRequestContext } from '@playwright/test'
import { findEmptyIcons, observePage, openApp, test } from './fixtures.ts'
import { DIRECT_URL, PROXIED_URL, ROOT_PATH } from './prefix.ts'

// Приложение под префиксом (UVICORN_ROOT_PATH, docs/docker.md «Публикация под префиксом»). Прокси стенда отвечает 404 на всё мимо
// префикса, поэтому забытый путь от корня — в запросе, ассете или значке — виден как запрос «не к приложению» и ответ с ошибкой.

test.describe.configure({ mode: 'serial' }) // вход включается на общем для этих тестов backend

const ADMIN = { username: 'admin', password: 'Admin1234' }
const API = `${DIRECT_URL}${ROOT_PATH}/api/v1` // напрямую, минуя прокси: только так разрешена первичная настройка входа

/** Выключает вход, если он остался включённым: иначе повторный прогон начался бы с формы входа. */
async function disableAuth(request: APIRequestContext): Promise<void> {
  const login = await request.post(`${API}/auth/login`, { data: ADMIN })
  if (!login.ok()) return
  const { token } = (await login.json()) as { token: string }
  await request.put(`${API}/auth/settings`, { data: { enabled: false }, headers: { Authorization: `Bearer ${token}` } })
}

test('через прокси: меню, значки и вложенный маршрут — без запросов мимо префикса', async ({ page, request }) => {
  const observation = observePage(page, `${PROXIED_URL}/`)
  const diagram = await request.post(`${API}/diagrams`, { data: { name: `Префикс ${Date.now()}-${Math.random()}` } })
  expect(diagram.status()).toBe(201)
  const { id } = (await diagram.json()) as { id: string }
  const refused: string[] = []
  page.on('response', (response) => response.status() >= 400 && refused.push(`${response.status()} ${response.url()}`))

  await openApp(page, `${PROXIED_URL}/`)
  const links = await page.locator('.sidebar .nav a').evaluateAll((items) => items.map((item) => item.getAttribute('href') ?? ''))
  expect(links.length).toBeGreaterThan(10)
  expect(links.filter((href) => !href.startsWith(`${ROOT_PATH}/`))).toEqual([])
  for (const href of links) {
    await page.locator(`.sidebar .nav a[href="${href}"]`).click()
    await page.waitForLoadState('networkidle')
    expect(await findEmptyIcons(page), href).toEqual([])
  }

  await openApp(page, `${PROXIED_URL}/diagrams/${id}`) // прямой заход на вложенный маршрут: страницу отдаёт сервер
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: /Экспорт \.drawio/ }).click()
  await download

  expect(observation.foreignRequests).toEqual([])
  // ERR_ABORTED — интерфейс сам отменяет незавершённые запросы при переходе; мимо префикса это был бы ответ 404 в консоли
  expect(observation.failedRequests.filter((line) => !line.includes('ERR_ABORTED'))).toEqual([])
  // «Настройки» через прокси не получают список пользователей: первичная настройка входа разрешена только напрямую
  const allowed = `403 ${PROXIED_URL}/api/v1/auth/users`
  expect(refused.filter((line) => line !== allowed)).toEqual([])
  expect(observation.consoleErrors.filter((line) => !line.startsWith('Failed to load resource'))).toEqual([])
  expect(observation.pageErrors).toEqual([])
})

for (const path of ['/', `${ROOT_PATH}/`]) {
  test(`напрямую, минуя прокси, интерфейс открывается по адресу ${path}`, async ({ page }) => {
    const observation = observePage(page, `${DIRECT_URL}${ROOT_PATH}/`)

    await openApp(page, `${DIRECT_URL}${path}`)

    await expect(page).toHaveURL(`${DIRECT_URL}${ROOT_PATH}/dashboard`)
    expect(observation.consoleErrors).toEqual([])
    expect(observation.pageErrors).toEqual([])
    expect(await findEmptyIcons(page)).toEqual([])
  })
}

test('вход за префиксом: cookie выдаётся на префикс, переживает перезагрузку и работает при скачивании', async ({ page, request, context }) => {
  const observation = observePage(page, `${PROXIED_URL}/`)
  await disableAuth(request)
  const created = await request.post(`${API}/auth/users`, { data: { ...ADMIN, role: 'admin' } })
  expect([201, 409]).toContain(created.status())
  try {
    expect((await request.put(`${API}/auth/settings`, { data: { enabled: true } })).ok()).toBe(true)

    await page.goto(`${PROXIED_URL}/reports`)
    await expect(page).toHaveURL(`${PROXIED_URL}/login?redirect=/reports`)
    await page.locator('input[autocomplete="username"]').fill(ADMIN.username)
    await page.locator('input[type="password"]').fill(ADMIN.password)
    await page.locator('button[type="submit"]').click()
    await expect(page).toHaveURL(`${PROXIED_URL}/reports`)
    await openApp(page, `${PROXIED_URL}/reports`) // перезагрузка: сессия держится на cookie

    await expect(page).toHaveURL(`${PROXIED_URL}/reports`)
    expect((await context.cookies()).map((cookie) => cookie.path)).toContain(`${ROOT_PATH}/api`)
    const download = page.waitForEvent('download')
    await page
      .getByRole('button', { name: /Сформировать/ })
      .first()
      .click()
    await download
    expect(observation.foreignRequests).toEqual([])
  } finally {
    await disableAuth(request)
  }
})
