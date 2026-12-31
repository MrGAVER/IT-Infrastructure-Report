// Скачивание файла, который отдаёт сервер (отчёт, снимок из журнала аудита).
import { withBase } from '../appBase'
import { apiErrorFromResponse, notifyUnauthorizedIfNeeded } from './client'
import { saveBlob } from './saveBlob'

/**
 * Скачивает файл сервера, не уводя пользователя со страницы SPA. url — полный путь, уже с префиксом /api/v1.
 *
 * Не `<a href>`: это обычная навигация браузера, и при ошибке (401, 403, 503) пользователь видел бы общее «файл недоступен на сайте»
 * без причины. Файл читается через fetch и сохраняется как blob. Ошибка разбирается так же, как у `request()`: при 403/503 видно
 * сообщение сервера из `{detail}`, а при 401 приложению уходит `UNAUTHORIZED_EVENT`.
 *
 * @example
 *   await downloadFile('/api/v1/audit-log/42/snapshot', 'удалённое.json')
 */
export async function downloadFile(url: string, fileName: string): Promise<void> {
  const res = await fetch(withBase(url)) // сессия — в HttpOnly-cookie, браузер приложит её сам
  if (!res.ok) {
    const error = await apiErrorFromResponse(res)
    notifyUnauthorizedIfNeeded(res.status, url)
    throw error
  }
  saveBlob(await res.blob(), fileName)
}
