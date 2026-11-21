"""Library-level error type for expected, caller-correctable failures."""


class SamToolkitError(ValueError):
    """An expected failure whose message is safe to show to a tool client.

    Messages refer to files only by the caller-supplied relative path and never
    include absolute filesystem paths. Subclassing ValueError keeps existing
    callers that catch ValueError working.
    """
