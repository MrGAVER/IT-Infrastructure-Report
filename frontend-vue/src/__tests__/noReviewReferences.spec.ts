// Номера замечаний ревью (UI-04, ИБ-05, F-03…) и «память проекта» теряют смысл вместе с отчётом, который их выдал, а читатель кода не может
// открыть ни отчёт, ни память. В комментарии пишется ПОЧЕМУ так (инвариант); история — в CHANGELOG.md и git. Тот же шаблон и то же правило
// «исключений нет», что у backend/tests/test_code_style_limits.py для backend/app. Тесты (каталоги __tests__, *.spec.ts) не проверяются.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { relativeToSrc, sourceFiles } from './sourceFiles'

// В JS `\b` не понимает кириллицу, поэтому границы слов заданы через Юникод-свойства, а не через `\b`.
const NOT_BEFORE = '(?<![\\p{L}\\p{N}_])'
const NOT_AFTER = '(?![\\p{L}\\p{N}_])'
const REVIEW_REFERENCE = new RegExp(
  `память проекта|${NOT_BEFORE}(?:R\\d?-\\d+|(?:ИА|ИБ|BE|FE|UI|F)-\\d+|[AB]-\\d{2}|[СНП]-\\d+)${NOT_AFTER}|код-ревью|${NOT_BEFORE}ревью${NOT_AFTER}`,
  'iu',
)

function referencesIn(file: string): string[] {
  return readFileSync(file, 'utf-8')
    .split('\n')
    .flatMap((line, index) => (REVIEW_REFERENCE.test(line) ? [`${relativeToSrc(file)}:${index + 1}`] : []))
}

describe('комментарии не ссылаются на номера замечаний ревью и на «память проекта»', () => {
  it.each([
    ['// закрывает F-09', true],
    ['/* UI-04: окно */', true],
    ['// ИБ-05 усечённый список', true],
    ['// по итогам код-ревью', true],
    ['// замечание ревью 2.158.0', true],
    ['// см. память проекта', true],
    ['// UTF-16 и base-64 — не замечания', false],
    ['// ревьюер смотрит на diff', false],
    ['const F1 = 1', false],
  ])('шаблон: %s → %s', (text, expected) => {
    expect(REVIEW_REFERENCE.test(text)).toBe(expected)
  })

  it('в исходниках интерфейса (ts, vue, css) ссылок нет', () => {
    const offenders = [...sourceFiles(undefined, false, /\.(ts|vue|css)$/)].flatMap(referencesIn)

    expect(offenders, 'замените номер замечания описанием инварианта (почему так)').toEqual([])
  })
})
