// npm 12 блокирует install-скрипты зависимостей и предупреждает о тех, что не названы в `allowScripts` файла package.json. Скрипт зависимости —
// код, который выполняется при установке (в том числе при сборке EXE), поэтому решение по каждому пакету принимается явно, а не по умолчанию:
// новая зависимость с install-скриптом не должна пройти незамеченной.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { srcDir } from './sourceFiles'

interface Lock {
  packages: Record<string, { hasInstallScript?: boolean }>
}

function readJson<T>(name: string): T {
  return JSON.parse(readFileSync(join(srcDir, '..', name), 'utf-8')) as T
}

/** Имя пакета из пути в lock: `node_modules/@vueuse/core/node_modules/vue-demi` → `vue-demi`. */
function packageName(lockPath: string): string {
  return lockPath.slice(lockPath.lastIndexOf('node_modules/') + 'node_modules/'.length)
}

const lock = readJson<Lock>('package-lock.json')
const allowScripts = readJson<{ allowScripts?: Record<string, boolean> }>('package.json').allowScripts ?? {}
const packagesWithScripts = [
  ...new Set(
    Object.entries(lock.packages)
      .filter(([, info]) => info.hasInstallScript)
      .map(([lockPath]) => packageName(lockPath)),
  ),
]

describe('install-скрипты зависимостей названы в allowScripts', () => {
  it('у каждого пакета с install-скриптом есть явное решение', () => {
    const undecided = packagesWithScripts.filter((name) => !(name in allowScripts))

    expect(undecided, 'решение: npm install-scripts approve|deny <пакет> (записывается в allowScripts)').toEqual([])
  })

  it('в allowScripts нет записей о пакетах без install-скрипта', () => {
    const stale = Object.keys(allowScripts).filter((name) => !packagesWithScripts.includes(name))

    expect(stale, 'пакет удалён или скрипт исчез: уберите запись').toEqual([])
  })
})
