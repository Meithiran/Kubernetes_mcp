"""
MCP Tool Registry
The heart of the Model Context Protocol implementation.

Tools are Python functions decorated with @register_tool.
The registry auto-discovers them and exposes schemas for the LLM.
"""

import importlib
import inspect
import logging
import pkgutil
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Type

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class ToolParameter(BaseModel):
    name: str
    type: str
    description: str
    required: bool = True
    default: Optional[Any] = None
    enum: Optional[List[Any]] = None


class ToolDefinition(BaseModel):
    name: str
    description: str
    version: str = "1.0.0"
    category: str = "general"
    parameters: List[ToolParameter]
    returns: str = "dict"
    requires_confirmation: bool = False  # For destructive operations


class ToolExecutionResult(BaseModel):
    tool_name: str
    success: bool
    result: Optional[Any] = None
    error: Optional[str] = None
    execution_time_ms: float = 0.0
    metadata: Dict[str, Any] = {}


class MCPTool:
    """Wrapper around a registered tool function."""

    def __init__(
        self,
        func: Callable,
        definition: ToolDefinition,
    ):
        self.func = func
        self.definition = definition
        self._is_async = inspect.iscoroutinefunction(func)

    async def execute(self, **kwargs) -> ToolExecutionResult:
        start = datetime.utcnow()
        try:
            if self._is_async:
                result = await self.func(**kwargs)
            else:
                result = self.func(**kwargs)

            elapsed = (datetime.utcnow() - start).total_seconds() * 1000
            return ToolExecutionResult(
                tool_name=self.definition.name,
                success=True,
                result=result,
                execution_time_ms=elapsed,
            )
        except Exception as e:
            elapsed = (datetime.utcnow() - start).total_seconds() * 1000
            logger.error(f"Tool '{self.definition.name}' failed: {e}", exc_info=True)
            return ToolExecutionResult(
                tool_name=self.definition.name,
                success=False,
                error=str(e),
                execution_time_ms=elapsed,
            )

    def to_llm_schema(self) -> Dict[str, Any]:
        """
        Convert tool definition to LLM function-calling schema format.
        Compatible with OpenAI/Nova Pro function calling spec.
        """
        properties = {}
        required = []

        for param in self.definition.parameters:
            prop = {
                "type": param.type,
                "description": param.description,
            }
            if param.enum:
                prop["enum"] = param.enum
            if param.default is not None:
                prop["default"] = param.default

            properties[param.name] = prop
            if param.required:
                required.append(param.name)

        return {
            "type": "function",
            "function": {
                "name": self.definition.name,
                "description": self.definition.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }


class ToolRegistry:
    """
    Central registry for all MCP tools.
    Singleton pattern - one registry per application instance.
    """

    def __init__(self):
        self._tools: Dict[str, MCPTool] = {}
        self._categories: Dict[str, List[str]] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: List[ToolParameter],
        version: str = "1.0.0",
        category: str = "general",
        requires_confirmation: bool = False,
    ) -> Callable:
        """Decorator to register a function as an MCP tool."""

        def decorator(func: Callable) -> Callable:
            definition = ToolDefinition(
                name=name,
                description=description,
                version=version,
                category=category,
                parameters=parameters,
                requires_confirmation=requires_confirmation,
            )
            tool = MCPTool(func=func, definition=definition)
            self._tools[name] = tool

            if category not in self._categories:
                self._categories[category] = []
            self._categories[category].append(name)

            logger.debug(f"Registered MCP tool: {name} (category: {category})")
            return func

        return decorator

    def get_tool(self, name: str) -> Optional[MCPTool]:
        return self._tools.get(name)

    def list_tools(self, category: Optional[str] = None) -> List[ToolDefinition]:
        if category:
            names = self._categories.get(category, [])
            return [self._tools[n].definition for n in names if n in self._tools]
        return [tool.definition for tool in self._tools.values()]

    def get_llm_schemas(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return all tool schemas formatted for LLM function calling."""
        if category:
            names = self._categories.get(category, [])
            tools = [self._tools[n] for n in names if n in self._tools]
        else:
            tools = list(self._tools.values())
        return [tool.to_llm_schema() for tool in tools]

    def discover_tools(self):
        """
        Auto-discover and import all tool modules in the tools package.
        Called on application startup.
        """
        import app.mcp.tools as tools_pkg
        package_path = tools_pkg.__path__
        package_name = tools_pkg.__name__

        for _, module_name, _ in pkgutil.iter_modules(package_path):
            full_module_name = f"{package_name}.{module_name}"
            try:
                importlib.import_module(full_module_name)
                logger.info(f"Loaded tool module: {full_module_name}")
            except Exception as e:
                logger.error(f"Failed to load tool module {full_module_name}: {e}")

    async def execute_tool(
        self,
        tool_name: str,
        parameters: Dict[str, Any],
    ) -> ToolExecutionResult:
        """Execute a tool by name with given parameters."""
        tool = self.get_tool(tool_name)
        if not tool:
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=f"Tool '{tool_name}' not found in registry",
            )
        return await tool.execute(**parameters)


# Global singleton
tool_registry = ToolRegistry()