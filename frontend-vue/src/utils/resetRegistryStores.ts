// Сбрасывает кэши реестра после изменения, затронувшего сразу много разделов (восстановление из снимка): каждый раздел
// перечитает свои данные при следующем открытии (ensureLoaded). Справочники здесь не сбрасываются: вызывающий перечитывает их
// через reload(), чтобы подписи на открытой странице не пропадали на время загрузки.
import { useConnectionsStore } from '../stores/connections'
import { useConnectionsDashboardStore } from '../stores/connectionsDashboard'
import { useContainersStore } from '../stores/containers'
import { useDeviceStacksStore } from '../stores/deviceStacks'
import { useDevicesStore } from '../stores/devices'
import { useDiagramStore } from '../stores/diagram'
import { useInformationSystemsStore } from '../stores/informationSystems'
import { useVLANDomainsStore } from '../stores/vlanDomains'
import { useVLANsStore } from '../stores/vlans'
import { useVMsStore } from '../stores/vms'

export function resetRegistryStores(): void {
  const stores = [
    useConnectionsStore,
    useConnectionsDashboardStore,
    useContainersStore,
    useDeviceStacksStore,
    useDevicesStore,
    useDiagramStore,
    useInformationSystemsStore,
    useVLANDomainsStore,
    useVLANsStore,
    useVMsStore,
  ]
  for (const useStore of stores) useStore().$reset()
}
