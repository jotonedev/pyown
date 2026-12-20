from __future__ import annotations

import abc
import builtins
import copy
import re
from enum import StrEnum
from re import Pattern
from typing import Any, Final, Self

from ..exceptions import InvalidMessage, InvalidTag
from ..tags import Where, Who
from ..tags.base import VALID_TAG_CHARS, is_valid_tag

__all__ = [
    "BaseMessage",
    "GenericMessage",
    "MessageType",
    "parse_message",
]


class MessageType(StrEnum):
    """Enumerates the types of messages that can be sent on the OpenWebNet bus."""

    ACK = "ACK"
    NACK = "NACK"
    NORMAL = "NORMAL"
    STATUS_REQUEST = "STATUS REQUEST"
    DIMENSION_REQUEST = "DIMENSION REQUEST"
    DIMENSION_WRITING = "DIMENSION WRITING"
    DIMENSION_RESPONSE = "DIMENSION RESPONSE"
    GENERIC = "GENERIC"


class BaseMessage(abc.ABC):
    """Base class for all the messages from the OpenWebNet bus.

    It defines the structure of the messages and the methods to parse and create them.

    Attributes:
        prefix (str): Prefix of the message
        suffix (str): Suffix of the message
        separator (str): Separator of the tags
    """

    _type: MessageType = MessageType.GENERIC  # Type of the message
    _tags: Any  # Contains the tags of the message

    prefix: Final[str] = "*"  # Prefix of the message
    suffix: Final[str] = "##"  # Suffix of the message
    separator: Final[str] = "*"  # Separator of the tags

    _regex: Pattern[str] = re.compile(r"^\*[0-9#*]*##$")  # Regex pattern used to match the message

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.__module__ == __name__ and cls.__name__ == "GenericMessage":
            _BUILTIN_SUBCLASSES.add(cls)
        elif cls.__module__ in _BUILTIN_MODULES:
            _BUILTIN_BY_TYPE[cls._type] = cls
            _BUILTIN_SUBCLASSES.add(cls)

    @abc.abstractmethod
    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__}: {','.join([str(tag) for tag in self._tags])}>"

    def __hash__(self) -> int:
        return hash((self._type, self._tags))

    def __eq__(self, other) -> bool:
        if isinstance(other, self.__class__):
            return self._type == other._type and self._tags == other._tags
        return False

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    @classmethod
    def pattern(cls) -> Pattern[str]:
        """Returns the regex pattern used to match the message represented by the class.

        Returns:
            Pattern[str]: The regex pattern used to match the message
        """
        return cls._regex

    @property
    def tags(self) -> tuple[str, ...] | list[str]:
        """Returns a copy of the tags.

        The tags are the elements that compose the message, like the WHO, WHAT, WHERE, etc.

        Returns:
            tuple[str, ...] | list[str]: The tags of the message
        """
        # Returns a new copy of the tags to avoid modifications
        return copy.deepcopy(self._tags)

    @property
    def type(self) -> MessageType:
        """Returns the type of the message.

        Returns:
            MessageType: The type of the message
        """
        return self._type

    @property
    @abc.abstractmethod
    def message(self) -> str:
        """Returns the message represented by the class.

        This function is equivalent to the `__str__` method.

        Returns:
            str: The message
        """
        raise NotImplementedError

    @property
    def bytes(self) -> builtins.bytes:
        """Returns the message encoded in bytes.

        Returns:
            bytes: The message encoded in bytes
        """
        return self.message.encode("ascii")

    @classmethod
    def parse(cls, tags: list[str]) -> BaseMessage:
        """Parses the tags of a message and returns an instance of the class.

        Subclasses override this; the base implementation only signals it is missing.
        """
        raise NotImplementedError

    @property
    def who(self) -> Who | None:
        """Returns the WHO tag of the message."""
        return None

    @property
    def where(self) -> Where | None:
        """Returns the WHERE tag of the message."""
        return None


_BUILTIN_MODULES: Final[frozenset[str]] = frozenset(
    {
        "pyown.messages.ack",
        "pyown.messages.nack",
        "pyown.messages.normal",
        "pyown.messages.status",
        "pyown.messages.dimension",
    }
)
_BUILTIN_BY_TYPE: dict[MessageType, type[BaseMessage]] = {}
_BUILTIN_SUBCLASSES: set[type[BaseMessage]] = set()
_VALID_BODY_CHARS: Final[frozenset[str]] = frozenset(VALID_TAG_CHARS + BaseMessage.separator)


class GenericMessage(BaseMessage):
    """Represents a generic message.

    This is used when the message has an unknown structure, or to send specific messages that
    don't need a specific class to represent them.
    """

    def __init__(self, tags: list[str]):
        self._tags = tags

    @property
    def message(self) -> str:
        """Returns the string representation of the message.

        Returns:
            str: The message
        """
        return f"*{'*'.join(self._tags)}##"

    @classmethod
    def parse(cls, tags: list[str]) -> Self:
        """Parses the tags of a message from the OpenWebNet bus.

        In this case, it only checks if the tags are correct.

        Args:
            tags: The tags of the message

        Returns:
            GenericMessage: The instance of the class
        """
        for tag in tags:
            if not is_valid_tag(tag):
                raise InvalidTag(tag)

        return cls(tags=tags)


def parse_message(message: str) -> BaseMessage:
    """Parses a message from the OpenWebNet bus.

    Args:
        message (str): The message to parse

    Returns:
        BaseMessage: The appropriate message class instance,
            GenericMessage if the message has an unknown WHO tag or its structure is unknown
    """
    if message.count(BaseMessage.suffix) != 1:
        raise InvalidMessage(message=message)

    message = message.strip()

    if not (message.startswith(BaseMessage.prefix) and message.endswith(BaseMessage.suffix)):
        raise InvalidMessage(message)

    body = message.removeprefix(BaseMessage.prefix).removesuffix(BaseMessage.suffix)
    if not set(body) <= _VALID_BODY_CHARS:
        raise InvalidMessage(message)

    tags = body.split(BaseMessage.separator)
    tag_count = len(tags)
    first = tags[0]

    if tag_count == 2:
        if first == "#":
            second = tags[1]
            if second == "1":
                return _BUILTIN_BY_TYPE[MessageType.ACK].parse(tags)
            if second == "0":
                return _BUILTIN_BY_TYPE[MessageType.NACK].parse(tags)
        elif first.startswith("#"):
            return _BUILTIN_BY_TYPE[MessageType.STATUS_REQUEST].parse(tags)
    elif tag_count >= 3:
        if first.startswith("#") and len(first) >= 2:
            third = tags[2]
            if tag_count == 3 and "#" not in third:
                return _BUILTIN_BY_TYPE[MessageType.DIMENSION_REQUEST].parse(tags)
            if third.startswith("#") and "#" not in third[1:]:
                return _BUILTIN_BY_TYPE[MessageType.DIMENSION_WRITING].parse(tags)
            return _BUILTIN_BY_TYPE[MessageType.DIMENSION_RESPONSE].parse(tags)
        if tag_count == 3 and first:
            return _BUILTIN_BY_TYPE[MessageType.NORMAL].parse(tags)

    subclasses = BaseMessage.__subclasses__()
    if len(subclasses) > len(_BUILTIN_SUBCLASSES):
        for subclass in subclasses:
            if subclass in _BUILTIN_SUBCLASSES:
                continue
            if subclass.pattern().match(message) is not None:
                return subclass.parse(tags)

    # Default case
    return GenericMessage.parse(tags)
