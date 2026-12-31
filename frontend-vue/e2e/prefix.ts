// Адреса стенда «приложение под префиксом» (e2e/prefix.spec.ts): свой backend с --root-path и прокси перед ним, который префикс
// срезает, как nginx из docs/docker.md. Порты переопределяются на случай, если заняты.
export const ROOT_PATH = '/infra'
export const PREFIX_BACKEND_PORT = process.env.E2E_PREFIX_PORT ?? '8766'
export const PREFIX_PROXY_PORT = process.env.E2E_PREFIX_PROXY_PORT ?? '8767'
export const DIRECT_URL = `http://127.0.0.1:${PREFIX_BACKEND_PORT}`
export const PROXIED_URL = `http://127.0.0.1:${PREFIX_PROXY_PORT}${ROOT_PATH}`
