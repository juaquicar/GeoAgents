from django.utils import timezone

from .base import BaseTool, ToolResult
from .registry import register_tool


@register_tool
class PingTool(BaseTool):
    name = "utils.ping"
    description = "Returns pong with the given message."
    input_schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string"},
        },
        "required": ["message"],
    }

    def invoke(self, *, args, run=None, user=None, **kwargs) -> ToolResult:
        return ToolResult(ok=True, data={"pong": args["message"]})


@register_tool
class NowTool(BaseTool):
    name = "utils.now"
    description = "Returns the current date/time (ISO)."
    input_schema = {"type": "object", "properties": {}, "required": []}

    def invoke(self, *, args, run=None, user=None, **kwargs) -> ToolResult:
        return ToolResult(ok=True, data={"now": timezone.now().isoformat()})