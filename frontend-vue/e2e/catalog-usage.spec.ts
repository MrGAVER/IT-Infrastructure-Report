import { expect, type Locator, type Page } from '@playwright/test'
import { openApp, test } from './fixtures.ts'
import { cleanupSeeded, releaseProtocolUsage, seedProtocolUsage, type ProtocolUsage } from './seed.ts'

// Переходы из окна «Где используется» (Другие справочники) в настоящем браузере. jsdom раскладку не считает, поэтому
// только здесь видно, что нужное место формы прокручено в видимую область, а вложенные окна закрываются по одному.

let usage: ProtocolUsage

test.beforeEach(async ({ request }) => {
  usage = await seedProtocolUsage(request)
})
test.afterEach(async ({ request }) => {
  await releaseProtocolUsage(request, usage)
  await cleanupSeeded(request)
})

async function openUsageList(page: Page): Promise<Locator> {
  await openApp(page, '/other-catalogs?catalog=protocol-port-catalog')
  await page.getByPlaceholder('Поиск по значениям справочника…').fill(String(usage.protocolPort))
  await page.getByRole('button', { name: /^Используется в записях:/ }).click()
  return page.getByRole('dialog', { name: /^Где используется/ })
}

/** Клик по названию записи в списке; возвращает открывшуюся форму устройства. */
async function openRecord(page: Page, list: Locator, name: string): Promise<Locator> {
  await list.getByRole('button', { name: `${usage.deviceName} / ${name}`, exact: true }).click()
  const form = page.getByRole('dialog', { name: 'Редактировать устройство' })
  await expect(form).toBeVisible()
  return form
}

test('по порту: форма устройства раскрывает его и прокручивает к нему', async ({ page }) => {
  const form = await openRecord(page, await openUsageList(page), usage.portName)

  await expect(form.locator('.iface-detail-row')).toHaveCount(1)
  await expect(form.locator('.iface-row').nth(29)).toBeInViewport()
  await expect(form.locator('.iface-row').nth(0)).not.toBeInViewport()
})

test('по подинтерфейсу: раскрыт и виден именно он', async ({ page }) => {
  const form = await openRecord(page, await openUsageList(page), usage.subinterfaceName)

  const row = form.locator('.sub-row.is-focus')
  await expect(row).toHaveCount(1)
  await expect(row.getByLabel('Имя подинтерфейса')).toHaveValue(usage.subinterfaceName)
  await expect(row).toBeInViewport()
  await expect(form.locator('.sub-detail-row')).toHaveCount(1)
})

test('по группе портов: поверх формы открыто окно группы с раскрытым подинтерфейсом, Esc закрывает по одному', async ({ page }) => {
  const list = await openUsageList(page)
  await list.getByRole('button', { name: `${usage.deviceName} / ${usage.groupName}`, exact: true }).click()
  const group = page.getByRole('dialog', { name: 'Группа портов', exact: true })
  const form = page.getByRole('dialog', { name: 'Редактировать устройство' })

  await expect(group.locator('.sub-row.is-focus')).toBeInViewport()
  await expect(group.locator('.sub-detail-row')).toHaveCount(1)

  await page.keyboard.press('Escape')
  await expect(group).toHaveCount(0)
  await expect(form).toBeVisible()

  await page.keyboard.press('Escape')
  await expect(form).toHaveCount(0)
  await expect(list).toBeVisible()
})
