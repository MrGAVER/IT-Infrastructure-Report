import { expect, test as base, type Page } from '@playwright/test'

/**
 * `test` проекта: к обычному Playwright-`test` добавлен автоматический страж CSP. Любое нарушение Content-Security-Policy на любой
 * странице любого теста (inline-стиль или скрипт, внешний ресурс) валит тест, даже если сам тест консоль не проверяет: e2e идёт против
 * бэкенда с боевой политикой (start-backend.mjs), а `style-src 'self'` без `'unsafe-inline'` (код-ревью main 2026-12-02, п. 14)
 * держится только на том, что интерфейс ставит стили через CSSOM, а не атрибутом или тегом <style>. Спеки импортируют `test` отсюда.
 */
export const test = base.extend<{ cspGuard: void }>({
  cspGuard: [
    async ({ context }, use) => {
      const violations: string[] = []
      await context.addInitScript(() => {
        window.addEventListener('securitypolicyviolation', (event) => {
          console.error(
            `CSP-нарушение: ${event.effectiveDirective} — ${event.blockedURI || 'inline'} (${event.sourceFile}:${event.lineNumber}) ${event.sample}`,
          )
        })
      })
      const watch = (page: Page): void => {
        page.on('console', (message) => {
          if (message.type() === 'error' && message.text().startsWith('CSP-нарушение')) violations.push(message.text())
        })
      }
      context.pages().forEach(watch)
      context.on('page', watch)
      await use()
      expect(violations, 'нарушения Content-Security-Policy в браузере').toEqual([])
    },
    { auto: true },
  ],
})

const ADMIN = {
  id: 'e2e-admin',
  username: 'admin',
  role: 'admin',
  is_active: true,
  last_login_at: null,
  locked: false,
  created_at: '2026-01-01T00:00:00',
}

/**
 * Включает в интерфейсе аутентификацию и входит администратором, не трогая реальный backend (на нём она выключена):
 * с учётной записью в сайдбаре появляются блок пользователя и «Выйти», а в топбаре — чип с меню — то есть самое длинное меню.
 * Вызывать до page.goto().
 */
export async function signInAsAdmin(page: Page): Promise<void> {
  await page.route('**/api/v1/auth/status', (route) => route.fulfill({ json: { enabled: true } }))
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: { enabled: true, user: ADMIN } }))
}

/** Открывает маршрут и ждёт, пока отрисуется каркас и догрузятся шрифты и данные экрана. */
export async function openApp(page: Page, route: string): Promise<void> {
  await page.goto(route)
  await page.locator('.topbar').waitFor()
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => document.fonts.ready)
}

export interface PageObservation {
  /** Сообщения console.error (в том числе нарушения CSP и «Failed to load resource»). */
  consoleErrors: string[]
  /** Необработанные исключения в странице. */
  pageErrors: string[]
  /** Запросы, завершившиеся сетевой ошибкой. */
  failedRequests: string[]
  /** Запросы не к origin приложения (data:/blob: не в счёт) — внешний CDN, шрифты, аналитика. */
  foreignRequests: string[]
}

/** Подписывается на события страницы; вызывать до page.goto(). Результат наполняется по ходу работы. */
export function observePage(page: Page, origin: string): PageObservation {
  const observation: PageObservation = { consoleErrors: [], pageErrors: [], failedRequests: [], foreignRequests: [] }
  page.on('console', (message) => {
    if (message.type() === 'error') observation.consoleErrors.push(message.text())
  })
  page.on('pageerror', (error) => observation.pageErrors.push(error.message))
  page.on('requestfailed', (request) => observation.failedRequests.push(`${request.url()} — ${request.failure()?.errorText ?? 'неизвестная ошибка'}`))
  page.on('request', (request) => {
    const url = request.url()
    if (!url.startsWith(origin) && !url.startsWith('data:') && !url.startsWith('blob:')) observation.foreignRequests.push(url)
  })
  return observation
}

/**
 * Иконки спрайта, которые на странице видны, но не нарисовались: <use> на отсутствующий символ даёт пустой bbox
 * (так выглядели кнопки «Сформировать и скачать» без i-download). Возвращает href таких <use>.
 */
export async function findEmptyIcons(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    Array.from(document.querySelectorAll('svg use'))
      .filter((use) => {
        const svg = (use as SVGUseElement).ownerSVGElement
        return svg !== null && svg.getBoundingClientRect().width > 0
      })
      .filter((use) => (use as SVGUseElement).getBBox().width === 0)
      .map((use) => use.getAttribute('href') ?? ''),
  )
}
