# Import builtins for side-effect registration
from uloop.tools.builtin import filesystem as _filesystem  # noqa: F401
from uloop.tools.builtin import http as _http  # noqa: F401
from uloop.tools.builtin import notify as _notify  # noqa: F401
from uloop.tools.builtin import shell as _shell  # noqa: F401
from uloop.tools.registry import get_registry, register_tool

__all__ = ["get_registry", "register_tool"]
