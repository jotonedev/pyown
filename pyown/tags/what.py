from .base import TagWithParameters

__all__ = [
    "What",
]


class What(TagWithParameters):
    """Represents the WHAT tag.

    The tag WHAT, identifies the action to make (ON lights, OFF lights, dimmer at 20%,
    shutters UP, shutters DOWN, etc...)
    """

    def with_parameter(self, parameter: str | int) -> "What":
        """Returns the tag with the specified parameter."""
        return What(f"{self}#{parameter}")
