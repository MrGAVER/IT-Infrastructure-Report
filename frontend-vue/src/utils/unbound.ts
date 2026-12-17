// «Отвязанные» записи — те, у которых не указано, где они размещены. Те же признаки, что у правил проверки данных (backend/app/services/
// consistency): vm_without_host, container_without_host, is_without_placement — поэтому пометка в списке и замечание в «Готовности отчёта»
// относятся к одним и тем же записям. Запись отвязывают, например, перед удалением устройства (DeviceDependentsPanel.vue).
import type { Container, InformationSystem, VirtualMachine } from '../api/types'

/** ВМ без физического устройства-хоста. */
export const isUnboundVM = (vm: Pick<VirtualMachine, 'physical_device_id'>): boolean => !vm.physical_device_id

/** Контейнер, не размещённый ни на ВМ, ни на устройстве. */
export const isUnboundContainer = (c: Pick<Container, 'physical_device_id' | 'virtual_machine_id'>): boolean => !c.physical_device_id && !c.virtual_machine_id

/** ИС без единого размещения. sources_count приходит только в списке (обогащение); в ответе на создание или правку его нет — тогда неизвестно, не «отвязана». */
export const isUnboundSystem = (s: Pick<InformationSystem, 'sources_count'>): boolean => s.sources_count === 0
