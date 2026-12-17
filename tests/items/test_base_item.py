import pytest

from pyown.client import BaseClient
from pyown.items.automation import Automation
from pyown.items.base import BaseItem
from pyown.items.camera import Camera
from pyown.items.energy import EnergyManagement
from pyown.items.gateway import Gateway
from pyown.items.lighting import Light
from pyown.tags import Who


class _MockClient(BaseClient):
    def __init__(self):
        pass

    async def loop(self):
        pass


def test_who_descriptor_on_classes() -> None:
    assert BaseItem.who == Who.LIGHTING
    assert Light.who == Who.LIGHTING
    assert Automation.who == Who.AUTOMATION
    assert Camera.who == Who.VIDEO_DOOR_ENTRY
    assert Gateway.who == Who.GATEWAY
    assert EnergyManagement.who == Who.ENERGY_MANAGEMENT


def test_who_descriptor_on_instances_and_custom_who() -> None:
    client = _MockClient()

    default_camera = Camera(client, "4000")
    assert default_camera.who == Who.VIDEO_DOOR_ENTRY

    custom_camera = Camera(client, "4000", who=Who.AUTOMATION)
    assert custom_camera.who == Who.AUTOMATION
    assert Camera.who == Who.VIDEO_DOOR_ENTRY

    custom_str_camera = Camera(client, "4000", who="2")
    assert custom_str_camera.who == Who.AUTOMATION

    with pytest.raises(AttributeError):
        default_camera.who = Who.LIGHTING  # type: ignore[misc]
