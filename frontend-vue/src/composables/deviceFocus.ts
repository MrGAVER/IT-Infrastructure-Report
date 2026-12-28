// Переход в форму устройства «к конкретному месту» (из окна использования справочника). Форма передаёт его вниз через
// provide: раскрыть подинтерфейс и открыть окно группы могут только вложенные блоки, и тянуть ради этого пропсы через всю
// таблицу портов не нужно. Значение задаётся один раз при открытии формы.
import type { InjectionKey } from 'vue'
import type { DeviceFocus } from '../api/types'

export const DEVICE_FOCUS: InjectionKey<DeviceFocus | null> = Symbol('deviceFocus')
