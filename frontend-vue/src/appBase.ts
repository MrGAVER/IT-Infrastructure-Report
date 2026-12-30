// Префикс, под которым опубликовано приложение (uvicorn --root-path): сервер записывает его в <meta name="app-base">, отдавая
// index.html (backend/app/spa.py). Сборка одна на все установки, поэтому префикс узнаётся при запуске, а не при сборке.
// Без префикса значение пустое, и все пути остаются прежними.
//
// Пример: при префиксе /infra withBase('/api/v1') → '/infra/api/v1'.

function readAppBase(): string {
  const content = document.querySelector('meta[name="app-base"]')?.getAttribute('content') ?? ''
  return content.replace(/\/+$/, '')
}

export const APP_BASE = readAppBase()

/** Путь от корня приложения (начинается с «/») → путь от корня сайта. */
export function withBase(path: string): string {
  return `${APP_BASE}${path}`
}

/** Адрес значка из спрайта public/icons.svg; в шаблонах — $icon('i-edit'). */
export function iconHref(name: string): string {
  return withBase(`/icons.svg#${name}`)
}
