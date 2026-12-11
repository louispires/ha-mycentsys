"""Diagnostic sensors from the operator overview."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import MyCentsysConfigEntry
from .const import (
    DOMAIN,
    FAMILY_SIREN,
    GWEB_PREFIX,
    MANUFACTURER,
    OPERATOR_STATUS,
    POWER_STATUS,
    THEFT_ALARM_STATUS,
    status_name,
)
from .coordinator import MyCentsysCoordinator, MyCentsysDevice
from .entity import MyCentsysEntity
from .sms_coordinator import SmsCoordinator


@dataclass(frozen=True, kw_only=True)
class MyCentsysSensorDescription(SensorEntityDescription):
    """A sensor fed from the device record or its overview."""

    value: Callable[[MyCentsysDevice], str | int | None]


SENSORS: tuple[MyCentsysSensorDescription, ...] = (
    MyCentsysSensorDescription(
        key="operator_status",
        name="Status",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(OPERATOR_STATUS.values())),
        value=lambda d: status_name(d.status.get("OperatorStatus"), OPERATOR_STATUS),
    ),
    MyCentsysSensorDescription(
        key="power_supply",
        name="Power supply",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(POWER_STATUS.values())),
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: status_name(d.status.get("PowerSupplyStatus"), POWER_STATUS),
    ),
    MyCentsysSensorDescription(
        key="theft_alarm",
        name="Theft alarm",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(THEFT_ALARM_STATUS.values())),
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: status_name(
            d.status.get("TheftAlarmState"), THEFT_ALARM_STATUS
        ),
    ),
    MyCentsysSensorDescription(
        key="wifi_rssi",
        name="Wi-Fi signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_registry_enabled_default=False,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.rssi,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyCentsysConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        MyCentsysSensor(coordinator, serial, description)
        for serial, device in coordinator.data.devices.items()
        if device.is_wifi and device.family != FAMILY_SIREN
        for description in SENSORS
    )
    sms = coordinator.sms
    if sms is not None and sms.page.device_id in coordinator.data.gweb_devices:
        device = coordinator.data.gweb_devices[sms.page.device_id]
        async_add_entities([MyCentsysLastSmsSensor(sms, device.name, device.imei)])


class MyCentsysSensor(MyCentsysEntity, SensorEntity):
    """Reads one field out of the cached device record."""

    entity_description: MyCentsysSensorDescription

    def __init__(
        self,
        coordinator: MyCentsysCoordinator,
        serial: str,
        description: MyCentsysSensorDescription,
    ) -> None:
        super().__init__(coordinator, serial)
        self.entity_description = description
        self._attr_unique_id = f"{serial}-{description.key}"

    @property
    def native_value(self) -> str | int | None:
        device = self.device
        if device is None:
            return None
        value = self.entity_description.value(device)
        options = self.entity_description.options
        # An enum sensor must never report a state outside its declared options.
        if options is not None and value is not None and value not in options:
            return None
        return value


class MyCentsysLastSmsSensor(CoordinatorEntity[SmsCoordinator], SensorEntity):
    """The newest text on a GSM device's SIM, with the rest as attributes."""

    _attr_has_entity_name = True
    _attr_name = "Last text"
    _attr_icon = "mdi:message-text"

    def __init__(self, sms: SmsCoordinator, name: str, imei: str) -> None:
        super().__init__(sms)
        device_id = sms.page.device_id
        self._attr_unique_id = f"{GWEB_PREFIX}{device_id}-last_sms"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{GWEB_PREFIX}{device_id}")},
            name=name,
            manufacturer=MANUFACTURER,
            model="G-Ultra (GSM)",
            serial_number=imei or None,
        )

    @property
    def native_value(self) -> str | None:
        latest = self.coordinator.data.latest if self.coordinator.data else None
        # A state is capped at 255 characters; the whole text is an attribute.
        return latest.text[:255] if latest else None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        latest = data.latest if data else None
        if latest is None:
            return {}
        return {
            "received": latest.received,
            "code": latest.code,
            "text": latest.text,
            "recent": [
                {"received": m.received, "text": m.text} for m in data.messages[:10]
            ],
        }
