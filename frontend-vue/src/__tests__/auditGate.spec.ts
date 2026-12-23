import { spawnSync } from 'node:child_process'
import { resolve } from 'node:path'
import { describe, it, expect } from 'vitest'
import { ALLOWLIST, AUDIT_UNAVAILABLE_HINT, advisoryId, collectAdvisories, describeAuditError, evaluateAudit, runNpmAudit } from '../../scripts/audit-gate.mjs'
import type { AllowRule, AuditReport } from '../../scripts/audit-gate.mjs'

const PICOMATCH_URL = 'https://github.com/advisories/GHSA-fc5q-39xc-vjpf'

/** Форма отчёта `npm audit --json`: у пакета с advisory в via — объект, у производных (fdir, vite…) — имена пакетов. */
function report(vulns: AuditReport['vulnerabilities']): AuditReport {
  return { vulnerabilities: vulns }
}
const picomatchReport = report({
  picomatch: { via: [{ source: 1247710, name: 'picomatch', severity: 'high', title: 'ReDoS', url: PICOMATCH_URL }] },
  fdir: { via: ['picomatch'] },
  vite: { via: ['fdir', 'tinyglobby'] },
})

const rule = (overrides: Partial<AllowRule> = {}): AllowRule => ({
  id: 'GHSA-fc5q-39xc-vjpf',
  package: 'picomatch',
  reason: 'нет исправления',
  expires: '2026-12-31',
  ...overrides,
})
const on = (day: string) => new Date(`${day}T12:00:00Z`)

describe('audit-gate: разбор отчёта', () => {
  it('id берётся из ссылки advisory, без ссылки — из числового source', () => {
    expect(advisoryId({ url: PICOMATCH_URL, source: 1 })).toBe('GHSA-fc5q-39xc-vjpf')
    expect(advisoryId({ source: 1247710 })).toBe('1247710')
  })

  it('собирает advisory только из объектов via: производные пакеты (строки) не считаются, повторы схлопываются', () => {
    const doubled = report({
      picomatch: { via: [{ source: 1, name: 'picomatch', severity: 'high', title: 'ReDoS', url: PICOMATCH_URL }] },
      'other-copy': { via: [{ source: 1, name: 'picomatch', severity: 'high', title: 'ReDoS', url: PICOMATCH_URL }, 'fdir'] },
    })

    expect(collectAdvisories(doubled).map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
  })

  it('пустой отчёт (нет уязвимостей) разбирается без ошибок', () => {
    expect(collectAdvisories({})).toEqual([])
    expect(evaluateAudit({}, { allowlist: [rule()], now: on('2026-11-18') })).toMatchObject({ failing: [], allowed: [], unused: [rule()] })
  })
})

describe('audit-gate: исключения', () => {
  it('уязвимость high без исключения валит гейт', () => {
    const out = evaluateAudit(picomatchReport, { allowlist: [], now: on('2026-11-18') })

    expect(out.failing.map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
    expect(out.allowed).toEqual([])
  })

  it('действующее исключение пропускает именно этот advisory', () => {
    const out = evaluateAudit(picomatchReport, { allowlist: [rule()], now: on('2026-11-18') })

    expect(out.failing).toEqual([])
    expect(out.allowed.map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
  })

  it('в последний день срока исключение ещё действует, на следующий — нет', () => {
    expect(evaluateAudit(picomatchReport, { allowlist: [rule()], now: on('2026-12-31') }).failing).toEqual([])

    const after = evaluateAudit(picomatchReport, { allowlist: [rule()], now: on('2027-01-01') })
    expect(after.failing.map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
    expect(after.expired.map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
  })

  it('исключение на один advisory не прикрывает другой advisory того же пакета', () => {
    const second = report({
      picomatch: {
        via: [
          { source: 1, name: 'picomatch', severity: 'high', title: 'ReDoS', url: PICOMATCH_URL },
          { source: 2, name: 'picomatch', severity: 'critical', title: 'Новая уязвимость', url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' },
        ],
      },
    })

    const out = evaluateAudit(second, { allowlist: [rule()], now: on('2026-11-18') })

    expect(out.failing.map((a) => a.id)).toEqual(['GHSA-aaaa-bbbb-cccc'])
    expect(out.allowed.map((a) => a.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
  })

  it('уровень ниже порога (moderate при пороге high) гейт не валит', () => {
    const moderate = report({
      pkg: { via: [{ source: 3, name: 'pkg', severity: 'moderate', title: 'Средняя', url: 'https://github.com/advisories/GHSA-1111-2222-3333' }] },
    })

    expect(evaluateAudit(moderate, { allowlist: [], now: on('2026-11-18') }).failing).toEqual([])
    expect(evaluateAudit(moderate, { allowlist: [], level: 'moderate', now: on('2026-11-18') }).failing).toHaveLength(1)
  })

  it('исключение, для которого advisory уже нет в отчёте, помечается как ненужное', () => {
    const out = evaluateAudit({}, { allowlist: [rule()], now: on('2026-11-18') })

    expect(out.unused.map((r) => r.id)).toEqual(['GHSA-fc5q-39xc-vjpf'])
  })

  it('неизвестный уровень серьёзности — ошибка, а не молчаливое «всё чисто»', () => {
    expect(() => evaluateAudit({}, { level: 'urgent' as never })).toThrow('Неизвестный уровень')
  })

  it('список исключений проекта: у каждого есть причина, срок в формате даты и id advisory', () => {
    for (const r of ALLOWLIST) {
      expect(r.id).toMatch(/^GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}$/)
      expect(r.expires).toMatch(/^\d{4}-\d{2}-\d{2}$/)
      expect(r.reason.length).toBeGreaterThan(40)
    }
  })

  it('исключение для picomatch снято: advisory GHSA-fc5q-39xc-vjpf отозван 2026-11-18, `npm audit` его больше не показывает', () => {
    expect(ALLOWLIST.map((r) => r.id)).not.toContain('GHSA-fc5q-39xc-vjpf')
  })
})

describe('audit-gate: причина ошибки самого npm audit', () => {
  // Форма отчёта npm при недоступном registry: текст — в message, а summary и detail пустые.
  const networkFailure: AuditReport = {
    message: 'request to https://registry.npmjs.org/-/npm/v1/security/audits/quick failed, reason: getaddrinfo ENOTFOUND registry.npmjs.org',
    error: { summary: '', detail: '' },
  }

  it('при пустых summary и detail берётся message — а не пустая причина', () => {
    expect(describeAuditError(networkFailure)).toContain('getaddrinfo ENOTFOUND registry.npmjs.org')
  })

  it('собирает message, summary, detail и code, пропуская пустые и повторяющиеся части', () => {
    const report: AuditReport = {
      message: 'Not Found - POST https://mirror.local/-/npm/v1/security/advisories/bulk',
      error: { code: 'E404', summary: 'Not Found - POST https://mirror.local/-/npm/v1/security/advisories/bulk', detail: '' },
    }
    expect(describeAuditError(report)).toBe('Not Found - POST https://mirror.local/-/npm/v1/security/advisories/bulk; E404')
  })

  it('в отчёте ничего нет — причина берётся из stderr, а без него — понятная заглушка, но не пустая строка', () => {
    expect(describeAuditError({ error: { summary: '' } }, ' npm warn audit request failed \n')).toBe('npm warn audit request failed')
    expect(describeAuditError({ error: {} }).length).toBeGreaterThan(20)
  })

  it('подсказка называет проверки registry, прокси и зеркала', () => {
    for (const needle of ['npm ping', 'npm config get registry', 'https-proxy', 'зеркало']) expect(AUDIT_UNAVAILABLE_HINT).toContain(needle)
  })

  it('недоступный registry: скрипт падает с кодом 2, показывает причину сети и подсказку (раньше причина была пустой)', () => {
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      npm_config_registry: 'http://127.0.0.1:9/',
      npm_config_fetch_retries: '0',
      npm_config_fetch_timeout: '5000',
      npm_config_noproxy: '127.0.0.1',
    }
    for (const proxy of ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy', 'npm_config_proxy', 'npm_config_https_proxy']) delete env[proxy]
    // vitest запускается из frontend-vue (там же package-lock.json, нужный npm audit), jsdom не даёт файловый import.meta.url.
    const result = spawnSync(process.execPath, [resolve(process.cwd(), 'scripts/audit-gate.mjs')], {
      encoding: 'utf8',
      env,
      cwd: process.cwd(),
      timeout: 60_000,
    })

    expect(result.status).toBe(2)
    expect(result.stderr).toMatch(/npm audit не выполнился: .*ECONNREFUSED/)
    expect(result.stderr).toContain('npm config get registry')
  }, 70_000)
})

describe('audit-gate: запуск npm audit', () => {
  const spawned =
    (stdout: string, extra: { status?: number; error?: Error } = {}) =>
    () => ({ stdout, stderr: '', status: 0, ...extra })

  it('передаёт оболочке одну строку без массива аргументов (иначе DEP0190)', () => {
    const calls: unknown[][] = []
    runNpmAudit((...args) => {
      calls.push(args)
      return spawned('{}')()
    })
    expect(calls).toEqual([['npm audit --omit=dev --json', { encoding: 'utf8', shell: true }]])
  })

  it('ненулевой код при найденных уязвимостях не считается ошибкой запуска', () => {
    expect(runNpmAudit(spawned('{"vulnerabilities":{}}', { status: 1 }))).toEqual({ vulnerabilities: {} })
  })

  it('ошибка запуска процесса пробрасывается', () => {
    expect(() => runNpmAudit(spawned('', { error: new Error('ENOENT') }))).toThrow('ENOENT')
  })

  it('не-JSON в ответе — ошибка, а не «чисто»', () => {
    expect(() => runNpmAudit(spawned('<html>', { status: 1 }))).toThrow('вернул не JSON')
  })

  it('отчёт с полем error — ошибка с причиной', () => {
    expect(() => runNpmAudit(spawned('{"error":{},"message":"ENOTFOUND"}'))).toThrow('ENOTFOUND')
  })
})
