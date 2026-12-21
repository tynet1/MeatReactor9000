"""Errors raised while reading from the game."""


class NuclearesError(Exception):
    """Base class for every error this package raises on a failed read."""


class RequestFailed(NuclearesError):
    """The server could not be reached, timed out or returned an error status."""


class ResponseInvalid(NuclearesError):
    """The server answered, but not in a form we can trust."""


class VariableNotFound(NuclearesError):
    """The game does not know the requested variable."""
