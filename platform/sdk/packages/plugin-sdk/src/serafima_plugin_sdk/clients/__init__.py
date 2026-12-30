from __future__ import annotations

from collections.abc import Awaitable, Callable

from serafima_plugin_api.context import CallContext, JsonObject

from .agent import AgentClient, AgentV1Client
from .assistant import AssistantClient, AssistantContextClient
from .assistant_ar import ARAssistantClient
from .assistant_sc import ScopedAssistantClient, ScopedAssistantContextClient
from .availability import ToolsV2Client
from .delivery import DeliveryClient
from .memory import MemoryEngineClient, MemoryLedgerClient
from .models import ModelClient
from .tools import ToolsClient, ToolsV1Client

type Caller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

__all__ = [
    "ARAssistantClient",
    "AgentClient",
    "AgentV1Client",
    "AssistantClient",
    "AssistantContextClient",
    "Caller",
    "DeliveryClient",
    "MemoryEngineClient",
    "MemoryLedgerClient",
    "ModelClient",
    "ScopedAssistantClient",
    "ScopedAssistantContextClient",
    "ToolsClient",
    "ToolsV1Client",
    "ToolsV2Client",
]
