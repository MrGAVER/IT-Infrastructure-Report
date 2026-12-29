// Окно редактирования объекта проблемы: открывается по нажатию на имя в находке (устройство, ВМ, контейнер, ИС, подключение).
// Объект берётся из стора раздела (тот же приём, что у списка устаревших подинтерфейсов на экране VLAN); после сохранения стор
// перечитывается, и вызывающий экран заново запускает проверку — исправленная проблема исчезает из списка.
import { ref } from 'vue'
import type { EntityTarget } from '../api/consistency'
import { isEditableEntity } from '../api/consistency'
import type { Connection, Container, Device, DeviceFocus, InformationSystem, VirtualMachine } from '../api/types'
import { useCatalogsStore } from '../stores/catalogs'
import { useConnectionsStore } from '../stores/connections'
import { useContainersStore } from '../stores/containers'
import { useDevicesStore } from '../stores/devices'
import { useInformationSystemsStore } from '../stores/informationSystems'
import { useVLANsStore } from '../stores/vlans'
import { useVMsStore } from '../stores/vms'
import { useToast } from './useToast'

/** Что нужно от стора: ensureLoaded() при сбое запроса НЕ бросает исключение (ошибка уходит в `error`, `loaded` остаётся false). */
interface EnsureStore {
  loaded: boolean
  error: string | null
  ensureLoaded(): Promise<void>
}

/** Сообщения зависят от экрана, открывшего окно; по умолчанию — «Проверка данных». */
const CHECK_TEXTS = {
  missing: (name: string) => `«${name}» не найден — запустите проверку заново`,
  saved: 'Сохранено. Проверка обновлена',
}

export function useFindingEditor(onSaved: () => Promise<void> | void, texts: typeof CHECK_TEXTS = CHECK_TEXTS) {
  const { notify, notifyError } = useToast()
  const devices = useDevicesStore()
  const vms = useVMsStore()
  const containers = useContainersStore()
  const systems = useInformationSystemsStore()
  const connections = useConnectionsStore()
  const catalogs = useCatalogsStore()
  const vlans = useVLANsStore()

  // Открыто не больше одного окна: у каждого типа своя форма, поэтому и ссылка своя.
  const device = ref<Device | null>(null)
  const focus = ref<DeviceFocus | null>(null)
  const vm = ref<VirtualMachine | null>(null)
  const container = ref<Container | null>(null)
  const system = ref<InformationSystem | null>(null)
  const connection = ref<Connection | null>(null)
  // Пока объект подгружается, повторное нажатие не должно открыть второе окно.
  const opening = ref(false)

  /** Раздел объекта: сам стор для поиска записи и перечитывания после сохранения. */
  function sectionOf(type: string) {
    if (type === 'physical_device') return devices
    if (type === 'virtual_machine') return vms
    if (type === 'container') return containers
    if (type === 'information_system') return systems
    if (type === 'connection') return connections
    return null
  }

  /** Сторы, которые форма объекта читает помимо самой записи: справочники (типы, модели, здания…), VLAN, устройства, ВМ.
   * В своём разделе их подгружает его onMounted; здесь раздела нет, и без явной загрузки форма открывалась с пустыми списками,
   * пока их случайно не загрузит другой раздел. Состав повторяет onMounted соответствующих разделов (Devices/VMs/Containers/
   * InformationSystems/Connections). */
  function relatedOf(type: string): EnsureStore[] {
    if (type === 'physical_device') return [catalogs, vlans]
    if (type === 'virtual_machine') return [catalogs, devices]
    if (type === 'container') return [catalogs, devices, vms]
    if (type === 'information_system') return [catalogs, devices, vms, containers]
    if (type === 'connection') return [catalogs, devices]
    return []
  }

  function close(): void {
    device.value = vm.value = container.value = system.value = connection.value = null
    focus.value = null
  }

  async function open(target: EntityTarget): Promise<void> {
    const section = isEditableEntity(target.type) ? sectionOf(target.type) : null
    if (!section || opening.value) return
    opening.value = true
    try {
      // Окно открывается только когда есть и сама запись, и всё, что нужно для заполнения формы.
      const related = relatedOf(target.type)
      await Promise.all([section, ...related].map((store) => store.ensureLoaded()))
      // ensureLoaded() сбой запроса не бросает, а кладёт в `error`: без этой проверки форма открылась бы с пустыми списками без единого
      // сообщения, а при сбое самого списка пользователь увидел бы «объект не найден» вместо причины.
      if (!section.loaded && section.error) {
        notify(`Не удалось загрузить «${target.name}»: ${section.error}`, 'error')
        return
      }
      const brokenRelated = related.find((store) => !store.loaded && store.error)
      if (brokenRelated) {
        notify(`Не удалось загрузить данные для формы: ${brokenRelated.error}`, 'error')
        return
      }
      const find = () => (section.all as { id: string }[]).find((item) => item.id === target.id)
      let record = find()
      if (!record) {
        // Стор мог быть загружен раньше, чем объект появился (его добавил другой пользователь): перечитываем один раз.
        await section.reload()
        record = find()
      }
      if (!record) {
        // Объект удалили или переименовали после проверки: окно открывать не на чем.
        notify(texts.missing(target.name), 'error')
        return
      }
      close()
      focus.value = target.focus ?? null
      if (target.type === 'physical_device') device.value = record as Device
      else if (target.type === 'virtual_machine') vm.value = record as VirtualMachine
      else if (target.type === 'container') container.value = record as Container
      else if (target.type === 'information_system') system.value = record as InformationSystem
      else connection.value = record as Connection
    } catch (err) {
      notifyError(err)
    } finally {
      opening.value = false
    }
  }

  async function saved(type: EntityTarget['type']): Promise<void> {
    close()
    try {
      await sectionOf(type)?.reload()
      await onSaved()
      notify(texts.saved, 'success')
    } catch (err) {
      notifyError(err)
    }
  }

  return { device, focus, vm, container, system, connection, opening, open, close, saved }
}
