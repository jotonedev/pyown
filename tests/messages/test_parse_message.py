import gc
import re
import time
from typing import Self

import pytest

from pyown.exceptions import InvalidMessage
from pyown.messages import (
    ACK,
    NACK,
    BaseMessage,
    DimensionRequest,
    DimensionResponse,
    DimensionWriting,
    GenericMessage,
    MessageType,
    NormalMessage,
    StatusRequest,
    parse_message,
)


@pytest.mark.parametrize(
    ("frame", "expected_cls", "expected_type", "check_roundtrip"),
    [
        ("*#*1##", ACK, MessageType.ACK, True),
        ("*#*0##", NACK, MessageType.NACK, True),
        ("*1*1*12##", NormalMessage, MessageType.NORMAL, True),
        ("*2*1*41#4#2##", NormalMessage, MessageType.NORMAL, True),
        ("*#1*12##", StatusRequest, MessageType.STATUS_REQUEST, True),
        ("*#1*41#4#2##", StatusRequest, MessageType.STATUS_REQUEST, True),
        ("*#13**1##", DimensionRequest, MessageType.DIMENSION_REQUEST, True),
        ("*#13*7#3*1##", DimensionRequest, MessageType.DIMENSION_REQUEST, True),
        ("*#13*1*##", DimensionRequest, MessageType.DIMENSION_REQUEST, True),
        ("*#13**#0*21*10*00*01##", DimensionWriting, MessageType.DIMENSION_WRITING, True),
        ("*#13*7#3*#0*21*10*00*01##", DimensionWriting, MessageType.DIMENSION_WRITING, True),
        ("*#13*1*#0##", DimensionWriting, MessageType.DIMENSION_WRITING, False),
        ("*#13*1*###", DimensionWriting, MessageType.DIMENSION_WRITING, False),
        ("*#13**1*1*1*1*2012##", DimensionResponse, MessageType.DIMENSION_RESPONSE, True),
        ("*#13*7#3*1*1*1*1*2012##", DimensionResponse, MessageType.DIMENSION_RESPONSE, True),
        ("*#13*1*1#2##", DimensionResponse, MessageType.DIMENSION_RESPONSE, False),
        ("*#13*1*#1#2##", DimensionResponse, MessageType.DIMENSION_RESPONSE, False),
        ("*98*1##", GenericMessage, MessageType.GENERIC, True),
        ("*##", GenericMessage, MessageType.GENERIC, True),
        ("*1##", GenericMessage, MessageType.GENERIC, True),
        ("*#*2##", GenericMessage, MessageType.GENERIC, True),
        ("**1*2##", GenericMessage, MessageType.GENERIC, True),
        ("*1*2*3*4##", GenericMessage, MessageType.GENERIC, True),
        # Whitespace-padded valid frames
        ("  *#*1##  \n", ACK, MessageType.ACK, True),
        ("\t*1*1*12##\r\n", NormalMessage, MessageType.NORMAL, True),
    ],
)
def test_parse_message_dispatch_equivalence(
    frame: str,
    expected_cls: type[BaseMessage],
    expected_type: MessageType,
    check_roundtrip: bool,
):
    parsed = parse_message(frame)
    assert type(parsed) is expected_cls
    assert parsed.type == expected_type
    if check_roundtrip:
        assert str(parsed) == frame.strip()


def test_parse_message_hash_prefix_edge_case():
    # `*#*1*2##` has tags ["#", "1", "2"]: `#` has length 1 so it does not match
    # Dimension* (which require `#` + at least one more char), and instead routes to
    # NormalMessage.parse(["#", "1", "2"]), which raises ValueError on Who("#").
    with pytest.raises(ValueError, match="not a valid Who"):
        parse_message("*#*1*2##")


def test_parse_message_empty_tags():
    req = parse_message("*#13**1##")
    assert isinstance(req, DimensionRequest)
    assert req.who == "13"
    assert req.where == ""
    assert req.dimension == "1"

    gen = parse_message("**1*2##")
    assert isinstance(gen, GenericMessage)
    assert gen.tags == ["", "1", "2"]

    empty = parse_message("*##")
    assert isinstance(empty, GenericMessage)
    assert empty.tags == [""]


@pytest.mark.parametrize(
    "invalid_frame",
    [
        "",
        "   ",
        "*1*1*12",
        "1*1*12##",
        "##",
        "*#",
        "*1*1*12##*2*1*12##",
        "*##*1##",
        "*1*2##extra",
        "extra*1*2##",
        "*1*a*12##",
        "*1*1*12!##",
        "*1* 1*12##",
        "*#13**1*abc##",
    ],
)
def test_parse_message_invalid_frames(invalid_frame: str):
    with pytest.raises(InvalidMessage):
        parse_message(invalid_frame)


def test_parse_message_custom_subclass_fallback():
    class CustomMessage(BaseMessage):
        _regex = re.compile(r"^\*99\*[0-9]+##$")

        def __init__(self, tags: list[str]):
            self._tags = tags

        @property
        def message(self) -> str:
            return f"*{'*'.join(self._tags)}##"

        @classmethod
        def parse(cls, tags: list[str]) -> Self:
            return cls(tags=tags)

    parsed: BaseMessage | None = None
    try:
        parsed = parse_message("*99*42##")
        assert isinstance(parsed, CustomMessage)
        assert parsed.tags == ["99", "42"]

        # Non-matching frames still fall back to GenericMessage
        generic = parse_message("*98*42##")
        assert isinstance(generic, GenericMessage)
        assert generic.tags == ["98", "42"]
    finally:
        del parsed
        del CustomMessage
        gc.collect()


def test_parse_message_zero_regex_calls_on_valid_frames(monkeypatch: pytest.MonkeyPatch):
    gc.collect()

    def fail_pattern(cls):
        raise AssertionError(f"pattern() should not be called on {cls.__name__}")

    monkeypatch.setattr(BaseMessage, "pattern", classmethod(fail_pattern))

    valid_frames = [
        "*#*1##",
        "*#*0##",
        "*1*1*12##",
        "*#1*12##",
        "*#13**1##",
        "*#13**#0*21*10*00*01##",
        "*#13**1*1*1*1*2012##",
        "*98*1##",
    ]
    for frame in valid_frames:
        parsed = parse_message(frame)
        assert str(parsed) == frame


def test_parse_message_malformed_redos_regression():
    malformed = "*" + "1" * 1000 + "X##"
    start = time.perf_counter()
    with pytest.raises(InvalidMessage):
        parse_message(malformed)
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert elapsed_ms < 10.0, f"parse_message took {elapsed_ms:.3f} ms"


def test_base_message_pattern_redos_regression():
    malformed = "*" + "1" * 1000 + "X##"
    pattern = BaseMessage.pattern()
    start = time.perf_counter()
    result = pattern.match(malformed)
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert result is None
    assert elapsed_ms < 10.0, f"BaseMessage.pattern().match took {elapsed_ms:.3f} ms"
