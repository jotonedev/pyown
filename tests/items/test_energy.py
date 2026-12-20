import pytest

from pyown.client import BaseClient
from pyown.exceptions import InvalidTag
from pyown.items.energy import EnergyManagement, TypeEnergy
from pyown.tags import Where


class _MockClient(BaseClient):
    def __init__(self) -> None:
        pass

    async def loop(self) -> None:
        pass


@pytest.mark.parametrize(
    ("where_value", "expected_type"),
    [
        ("11", TypeEnergy.STOP_GO),
        ("1127", TypeEnergy.STOP_GO),
        ("51", TypeEnergy.POWER_METER),
        ("5255", TypeEnergy.POWER_METER),
        ("71#0", TypeEnergy.ACTUATOR),
        ("7255#0", TypeEnergy.ACTUATOR),
    ],
)
def test_energy_management_valid_where_tags(where_value: str, expected_type: TypeEnergy) -> None:
    client = _MockClient()
    item = EnergyManagement(client, Where(where_value))
    assert item.get_type() is expected_type


@pytest.mark.parametrize(
    "where_value",
    [
        "7",
        "99",
        "71",
        "7#0",
        "7#1",
        "71#1",
        "7#0#1",
        "71#0#1",
        "1",
        "5",
    ],
)
def test_energy_management_invalid_where_tags_raise_invalid_tag(where_value: str) -> None:
    client = _MockClient()
    with pytest.raises(InvalidTag):
        EnergyManagement(client, Where(where_value))
