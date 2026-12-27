from app.tools.registry import ToolRegistry, registry
from app.tools.web import register_web_tools


def register_all_tools(target_registry: ToolRegistry = registry) -> None:
    """Registers all enabled built-in tools into the given registry."""
    register_web_tools(target_registry)