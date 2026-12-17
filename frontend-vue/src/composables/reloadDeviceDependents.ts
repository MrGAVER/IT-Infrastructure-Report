// После удаления устройства вместе с вложенными данными исчезают его подключения, членство в стеке и домене VLAN, привязка СКЗИ.
// Сторы, которые уже загружены в этой сессии, повторно данные не читают (ensureLoaded), поэтому без перечитывания «Подключения»,
// «Стеки устройств», «Домены VLAN» и справочники показали бы удалённое до перезагрузки страницы. Не загруженные сторы не трогаются:
// они прочитают актуальные данные при первом открытии экрана.
import { useCatalogsStore } from '../stores/catalogs'
import { useConnectionsStore } from '../stores/connections'
import { useDeviceStacksStore } from '../stores/deviceStacks'
import { useVLANDomainsStore } from '../stores/vlanDomains'
import { useVLANsStore } from '../stores/vlans'

/** Перечитывает загруженные сторы, зависящие от устройств. Ошибка одного не мешает остальным (их сторы сами показывают сообщение). */
export async function reloadDeviceDependents(): Promise<void> {
  const stores = [useConnectionsStore(), useDeviceStacksStore(), useVLANDomainsStore(), useVLANsStore(), useCatalogsStore()]
  await Promise.allSettled(stores.filter((store) => store.loaded).map((store) => store.reload()))
}
