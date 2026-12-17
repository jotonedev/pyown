import pytest

from pyown.exceptions import InvalidTag
from pyown.items.energy.enums import DimensionEnergy, WhatEnergy
from pyown.items.lighting.base import WhatLight
from pyown.tags import Dimension, What
from pyown.tags.base import Tag, TagWithParameters


def test_tag_with_params() -> None:
    # Check if value is correctly parsed
    tag = TagWithParameters("123")
    assert tag.tag == "123"
    assert tag.parameters == []
    assert tag == "123"

    # Check if parameters are correctly parsed
    tag = TagWithParameters("123#512#123#1#22#1213")
    assert tag.tag == "123"
    assert tag.parameters == ["512", "123", "1", "22", "1213"]
    assert tag == "123#512#123#1#22#1213"

    # Check if tag is parsed when value is missing
    tag = TagWithParameters("#512#123#1#22#1213")
    assert tag.tag == ""

    # Check the empty tag
    tag = TagWithParameters("")
    assert tag.tag == ""
    assert tag.parameters == []
    assert tag == ""

    # Check if invalid characters raise an exception
    with pytest.raises(InvalidTag):
        TagWithParameters("123#512#123#-1")

    with pytest.raises(InvalidTag):
        TagWithParameters("123#param1#param2")

    with pytest.raises(InvalidTag):
        TagWithParameters("#param1#param2")


def test_tag() -> None:
    tag = Tag("123")
    assert tag.tag == "123"
    assert tag.parameters is None
    assert tag == "123"

    # In some type of messages the tag is prefixed with a hash even if it doesn't allow for parameters
    tag = Tag("#123")
    assert tag.tag == "123"
    assert tag.parameters is None
    assert tag == "#123"

    # Check the empty tag
    tag = Tag("")
    assert tag.tag == ""
    assert tag.parameters is None
    assert tag == ""

    # Check if invalid characters raise an exception
    with pytest.raises(InvalidTag):
        Tag("123sjkkw")


def test_conversion_to_params_tag() -> None:
    tag = Tag("123")

    assert tag.with_parameter("1") == TagWithParameters("123#1")

    tag = TagWithParameters("123#1")
    assert tag.with_parameter("1") == TagWithParameters("123#1#1")

    tag = tag.with_parameter("1")
    assert tag == TagWithParameters("123#1#1")


def test_subclass_with_parameter() -> None:
    dim = Dimension("51").with_parameter(1)
    assert isinstance(dim, Dimension)
    assert dim == Dimension("51#1")

    what = What("1").with_parameter(5)
    assert isinstance(what, What)
    assert what == What("1#5")

    energy_dim = DimensionEnergy.TOTALIZERS.with_parameter(1)
    assert isinstance(energy_dim, Dimension)
    assert energy_dim == Dimension("72#1")

    energy_what = WhatEnergy.SEND_DAILY_REPORT.with_parameter(7).with_parameter(10)
    assert isinstance(energy_what, What)
    assert energy_what == What("57#7#10")

    light_what = WhatLight.ON.with_parameter(5)
    assert isinstance(light_what, What)
    assert light_what == What("1#5")
