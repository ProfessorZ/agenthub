"""Domain errors raised by the board and translated by the HTTP and MCP layers."""


class BoardError(Exception):
    """Base class for every error the board raises on purpose."""


class NotFoundError(BoardError):
    """The referenced project, task, question or note does not exist."""


class ConflictError(BoardError):
    """The request is valid but clashes with the current state of the board."""


class InvalidError(BoardError):
    """The request itself is malformed, for example a blank title."""
