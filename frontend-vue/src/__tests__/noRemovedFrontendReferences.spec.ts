// Прежний vanilla-фронтенд (каталог frontend/) удалён в 2.60.0: его функций (syncVlanDomain(), rbRenderGridEditor(), saveForm…) в репозитории
// больше нет, и комментарий «портировано с X() прежнего vanilla-фронтенда» отсылает читателя в никуда. В комментарии пишется, что код делает
// и почему (инвариант); история переноса — в CHANGELOG.md и git. Тот же шаблон, что у noReviewReferences.spec.ts. Тесты не проверяются.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { relativeToSrc, sourceFiles } from './sourceFiles'

const REMOVED_FRONTEND_REFERENCE = /vanilla|ванил|до 2\.60\.0/i

function referencesIn(file: string): string[] {
  return readFileSync(file, 'utf-8')
    .split('\n')
    .flatMap((line, index) => (REMOVED_FRONTEND_REFERENCE.test(line) ? [`${relativeToSrc(file)}:${index + 1}`] : []))
}

describe('комментарии не ссылаются на удалённый vanilla-фронтенд', () => {
  it.each([
    ['// Портировано с syncVlanDomain() прежнего vanilla-фронтенда (до 2.60.0).', true],
    ['// как в vanilla-версии', true],
    ['// (до 2.60.0: lookupLabel/resourceMap)', true],
    ['// «Ванильный» JS без библиотек', true],
    ['// Vue 3 и Pinia: состояние в сторах', false],
    ['// выпущено в 2.61.0', false],
  ])('шаблон: %s → %s', (text, expected) => {
    expect(REMOVED_FRONTEND_REFERENCE.test(text)).toBe(expected)
  })

  it('в исходниках интерфейса (ts, vue, css) ссылок нет', () => {
    const offenders = [...sourceFiles(undefined, false, /\.(ts|vue|css)$/)].flatMap(referencesIn)

    expect(offenders, 'опишите, что код делает и почему; история переноса — в CHANGELOG.md и git').toEqual([])
  })
})
