import { describe, it, expect } from 'vitest'
import {
  filterVlansByQuery,
  filterVlansForDeviceDomains,
  groupVlanRemovalMessage,
  mergeDomainVlansIntoDraft,
  reconcileVlanIds,
  removeDomainVlansFromDraft,
  vlanLabel,
} from '../vlan'
import type { DeviceVlanDraftRow, VLANDefinition } from '../../api/types'

function vlan(overrides: Partial<VLANDefinition> = {}): VLANDefinition {
  return { id: 'v-1', vlan_id: 10, name: 'Гостевой', description: '', domain_id: null, domain_name: '', devices: [], ...overrides }
}

describe('vlanLabel', () => {
  it('без домена — "номер — имя"', () => {
    expect(vlanLabel(vlan())).toBe('10 — Гостевой')
  })

  it('с доменом — добавляет "[имя домена]"', () => {
    expect(vlanLabel(vlan({ domain_id: 'dom-1', domain_name: 'Филиал-1' }))).toBe('10 — Гостевой [Филиал-1]')
  })
})

describe('mergeDomainVlansIntoDraft', () => {
  const definitions = [
    vlan({ id: 'v-30', vlan_id: 30, name: 'Серверы', description: 'DMZ', domain_id: 'dom-1' }),
    vlan({ id: 'v-10', vlan_id: 10, name: 'Гостевой', domain_id: 'dom-1' }),
    vlan({ id: 'v-99', vlan_id: 99, name: 'Чужой', domain_id: 'dom-2' }),
    vlan({ id: 'v-1', vlan_id: 1, name: 'default', domain_id: null }),
  ]

  it('добавляет только VLAN выбранного домена, по возрастанию номера, с описанием из определения', () => {
    const result = mergeDomainVlansIntoDraft([], definitions, 'dom-1')
    expect(result.map((r) => r.vlan_id)).toEqual(['v-10', 'v-30'])
    expect(result[1]).toEqual({ vlan_id: 'v-30', ip_address: '', prefix_length: '', is_management: false, description: 'DMZ' })
  })

  it('не дублирует уже присутствующие VLAN и не трогает существующие строки (включая пустые)', () => {
    const existing: DeviceVlanDraftRow[] = [
      { id: 'dv-1', vlan_id: 'v-10', ip_address: '10.0.0.1', prefix_length: '24', is_management: true, description: 'моё' },
      { vlan_id: '', ip_address: '', prefix_length: '', is_management: false, description: '' },
    ]
    const result = mergeDomainVlansIntoDraft(existing, definitions, 'dom-1')
    expect(result).toHaveLength(3)
    expect(result[0]).toBe(existing[0])
    expect(result[1]).toBe(existing[1])
    expect(result[2].vlan_id).toBe('v-30')
  })

  it('VLAN домена добавляется, даже если в черновике уже есть локальный VLAN с тем же номером', () => {
    // Сопоставление идёт по id определения, не по номеру: локальный VLAN 10 и VLAN 10 домена — разные записи.
    const withLocal = [...definitions, vlan({ id: 'v-10-local', vlan_id: 10, name: 'Локальный', domain_id: null })]
    const existing: DeviceVlanDraftRow[] = [{ id: 'dv-1', vlan_id: 'v-10-local', ip_address: '', prefix_length: '', is_management: false, description: '' }]

    const result = mergeDomainVlansIntoDraft(existing, withLocal, 'dom-1')

    expect(result.map((r) => r.vlan_id)).toEqual(['v-10-local', 'v-10', 'v-30'])
  })

  it('у домена нет VLAN или все уже добавлены — возвращает тот же массив (без мутации входа)', () => {
    const existing: DeviceVlanDraftRow[] = [
      { vlan_id: 'v-10', ip_address: '', prefix_length: '', is_management: false, description: '' },
      { vlan_id: 'v-30', ip_address: '', prefix_length: '', is_management: false, description: '' },
    ]
    expect(mergeDomainVlansIntoDraft(existing, definitions, 'dom-1')).toBe(existing)
    expect(mergeDomainVlansIntoDraft(existing, definitions, 'dom-без-vlan')).toBe(existing)
    expect(existing).toHaveLength(2)
  })
})

describe('removeDomainVlansFromDraft', () => {
  const definitions = [
    vlan({ id: 'v-10', vlan_id: 10, name: 'A', domain_id: 'dom-1' }),
    vlan({ id: 'v-20', vlan_id: 20, name: 'B', domain_id: 'dom-1' }),
    vlan({ id: 'v-99', vlan_id: 99, name: 'C', domain_id: 'dom-2' }),
    vlan({ id: 'v-1', vlan_id: 1, name: 'default', domain_id: null }),
  ]
  const draft = (vlanId: string, extra: Partial<DeviceVlanDraftRow> = {}): DeviceVlanDraftRow => ({
    vlan_id: vlanId,
    ip_address: '',
    prefix_length: '',
    is_management: false,
    description: '',
    ...extra,
  })

  it('убирает несохранённые строки VLAN отменяемого домена (в том числе введённые вручную), остальные не трогает', () => {
    const rows = [draft('v-10'), draft('v-99'), draft('v-1'), draft('v-20', { ip_address: '10.0.20.1' }), draft('')]
    expect(removeDomainVlansFromDraft(rows, definitions, 'dom-1').map((r) => r.vlan_id)).toEqual(['v-99', 'v-1', ''])
  })

  it('сохранённые строки (с id) остаются: они не могут принадлежать домену без членства', () => {
    const rows = [draft('v-10', { id: 'dv-1' }), draft('v-20')]
    expect(removeDomainVlansFromDraft(rows, definitions, 'dom-1')).toEqual([rows[0]])
  })

  it('нечего убирать — тот же массив, вход не мутируется', () => {
    const rows = [draft('v-99'), draft('v-1')]
    expect(removeDomainVlansFromDraft(rows, definitions, 'dom-1')).toBe(rows)
    expect(rows).toHaveLength(2)
  })

  it('обратна mergeDomainVlansIntoDraft: включение и отмена возвращают исходный черновик', () => {
    const original = [draft('v-99')]
    const joined = mergeDomainVlansIntoDraft(original, definitions, 'dom-1')
    expect(joined).toHaveLength(3)
    expect(removeDomainVlansFromDraft(joined, definitions, 'dom-1')).toEqual(original)
  })
})

describe('filterVlansForDeviceDomains', () => {
  const definitions = [
    vlan({ id: 'v-1', vlan_id: 1, name: 'default', domain_id: null }),
    vlan({ id: 'v-10', vlan_id: 10, name: 'Гостевой', domain_id: 'dom-1' }),
    vlan({ id: 'v-20', vlan_id: 20, name: 'Серверы', domain_id: 'dom-1' }),
    vlan({ id: 'v-99', vlan_id: 99, name: 'Чужой', domain_id: 'dom-2' }),
    vlan({ id: 'v-50', vlan_id: 50, name: 'Другой', domain_id: 'dom-3' }),
  ]

  it('устройство не в домене — только VLAN без домена', () => {
    expect(filterVlansForDeviceDomains(definitions, new Set()).map((d) => d.id)).toEqual(['v-1'])
  })

  it('устройство в домене — только VLAN этого домена, VLAN без домена и чужих доменов скрыты', () => {
    expect(filterVlansForDeviceDomains(definitions, new Set(['dom-1'])).map((d) => d.id)).toEqual(['v-10', 'v-20'])
  })

  it('устройство в нескольких доменах — объединение их VLAN в исходном порядке', () => {
    expect(filterVlansForDeviceDomains(definitions, new Set(['dom-2', 'dom-1'])).map((d) => d.id)).toEqual(['v-10', 'v-20', 'v-99'])
  })

  it('домен без VLAN даёт пустой список, входной массив не мутируется', () => {
    const copy = [...definitions]
    expect(filterVlansForDeviceDomains(definitions, new Set(['dom-unknown']))).toEqual([])
    expect(definitions).toEqual(copy)
  })
})

describe('reconcileVlanIds', () => {
  const opts = (...ids: string[]) => ids.map((id) => ({ id }))

  it('«Все VLAN» (признак) в trunk зеркалит все допустимые VLAN: новые появляются, снятые пропадают', () => {
    expect(reconcileVlanIds(['a', 'b'], 'trunk', true, opts('a', 'b'), opts('a', 'b', 'c', 'd'))).toEqual(['a', 'b', 'c', 'd'])
    expect(reconcileVlanIds(['a', 'b', 'c'], 'trunk', true, opts('a', 'b', 'c'), opts('a', 'c'))).toEqual(['a', 'c'])
  })

  it('полный набор, выбранный вручную (без признака), новых VLAN не получает', () => {
    const ids = ['a', 'b']
    expect(reconcileVlanIds(ids, 'trunk', false, opts('a', 'b'), opts('a', 'b', 'c'))).toBe(ids)
  })

  it('признак значим только в trunk: access и пустой режим новых VLAN не получают', () => {
    const ids = ['a']
    expect(reconcileVlanIds(ids, 'access', true, opts('a', 'b'), opts('a', 'b', 'c'))).toBe(ids)
    expect(reconcileVlanIds(ids, '', true, opts('a', 'b'), opts('a', 'b', 'c'))).toBe(ids)
  })

  it('с признаком на первой загрузке (прежних опций не было) набор становится всеми допустимыми VLAN', () => {
    expect(reconcileVlanIds([], 'trunk', true, [], opts('a', 'b'))).toEqual(['a', 'b'])
  })

  it('с признаком возвращает тот же массив, если набор уже совпадает с опциями (порядок не важен)', () => {
    const ids = ['b', 'a']
    expect(reconcileVlanIds(ids, 'trunk', true, opts('a', 'b'), opts('a', 'b'))).toBe(ids)
  })

  it('убирает VLAN, переставшие быть допустимыми, в любом режиме', () => {
    expect(reconcileVlanIds(['a', 'b'], 'trunk', false, opts('a', 'b'), opts('a'))).toEqual(['a'])
    expect(reconcileVlanIds(['b'], 'access', false, opts('a', 'b'), opts('a'))).toEqual([])
  })

  it('не трогает VLAN вне каталога опций, если опции не менялись (VLAN, назначенные ранее), и возвращает тот же массив', () => {
    const ids = ['legacy', 'a']
    expect(reconcileVlanIds(ids, 'trunk', false, opts('a'), opts('a'))).toBe(ids)
  })

  it('не мутирует входной массив', () => {
    const ids = ['a', 'b']
    reconcileVlanIds(ids, 'trunk', true, opts('a', 'b'), opts('a', 'b', 'c'))
    reconcileVlanIds(ids, 'trunk', false, opts('a', 'b'), opts('a'))
    expect(ids).toEqual(['a', 'b'])
  })
})

describe('filterVlansByQuery', () => {
  const v = (id: string, vlan_id: number, name: string, domain_name = '') =>
    ({ id, vlan_id, name, description: '', domain_id: null, domain_name, devices: [] }) as VLANDefinition
  const list = [v('a', 10, 'Серверы', 'Филиал-1'), v('b', 20, 'Гости'), v('c', 110, 'Серверы управления')]

  it('пустой и пробельный запрос возвращает тот же массив', () => {
    expect(filterVlansByQuery(list, '')).toBe(list)
    expect(filterVlansByQuery(list, '   ')).toBe(list)
  })

  it('ищет по номеру VLAN, имени и домену без учёта регистра', () => {
    expect(filterVlansByQuery(list, '20').map((x) => x.id)).toEqual(['b'])
    expect(filterVlansByQuery(list, 'ГОСТ').map((x) => x.id)).toEqual(['b'])
    expect(filterVlansByQuery(list, 'филиал').map((x) => x.id)).toEqual(['a'])
  })

  it('несколько слов — все должны встретиться (в любом порядке), порядок исходного списка сохраняется', () => {
    expect(filterVlansByQuery(list, 'серверы 110').map((x) => x.id)).toEqual(['c'])
    expect(filterVlansByQuery(list, 'управления серверы').map((x) => x.id)).toEqual(['c'])
    expect(filterVlansByQuery(list, 'серверы').map((x) => x.id)).toEqual(['a', 'c'])
  })

  it('ничего не найдено — пустой массив; исходный список не меняется', () => {
    expect(filterVlansByQuery(list, 'нет такого')).toEqual([])
    expect(list.map((x) => x.id)).toEqual(['a', 'b', 'c'])
  })
})

describe('groupVlanRemovalMessage', () => {
  const v = (id: string, vlan_id: number, name: string) =>
    ({ id, vlan_id, name, description: '', domain_id: null, domain_name: '', devices: [] }) as VLANDefinition
  const options = [v('a', 10, 'Серверы'), v('b', 20, 'Гости'), v('c', 30, 'Печать')]
  const g = (name: string, vlan_ids: string[]) => ({ name, vlan_ids })

  it('ни одна группа ничего не потеряла — null', () => {
    const groups = [g('Транки', ['a', 'b'])]
    expect(groupVlanRemovalMessage(groups, [g('Транки', ['a', 'b'])], options)).toBeNull()
    expect(groupVlanRemovalMessage([], [], options)).toBeNull()
  })

  it('один VLAN убран из одной группы: в сообщении VLAN и название группы', () => {
    const msg = groupVlanRemovalMessage([g('Транки', ['a', 'b'])], [g('Транки', ['a'])], options)
    expect(msg).toBe('Снятые с устройства VLAN (20 — Гости) убраны и из групп портов: «Транки».')
  })

  it('несколько VLAN и групп: VLAN без повторов в порядке списка опций, затронутые группы по порядку, нетронутые не упоминаются', () => {
    const before = [g('Транки', ['a', 'b', 'c']), g('Серверные', ['a']), g('Прочие', ['c'])]
    const after = [g('Транки', ['a']), g('Серверные', ['a']), g('Прочие', [])]
    expect(groupVlanRemovalMessage(before, after, options)).toBe(
      'Снятые с устройства VLAN (20 — Гости, 30 — Печать) убраны и из групп портов: «Транки», «Прочие».',
    )
  })

  it('группа без названия называется «без названия»; неизвестный VLAN показывается идентификатором', () => {
    const msg = groupVlanRemovalMessage([g('', ['zzz'])], [g('', [])], options)
    expect(msg).toBe('Снятые с устройства VLAN (zzz) убраны и из групп портов: «без названия».')
  })
})
