from __future__ import annotations

from collections.abc import Awaitable, Callable

from serafima_plugin_api.context import CallContext, JsonObject

from .agent import AgentClient, AgentV1Client
from .assistant import AssistantClient, AssistantContextClient
from .assistant_ar import ARAssistantClient
from .assistant_sc import ScopedAssistantClient, ScopedAssistantContextClient
from .delivery import DeliveryClient
from .models import ModelClient
from .tools import ToolsClient, ToolsV1Client
from .work import WorkClient
from .execution import ExecutionClient
from .verification import VerificationClient
from .work_control import WorkControlClient, OrchestrationClient
from .outcomes import AssistantOutcomesClient, WorkFailureClient
from .workspace import WorkspaceClient
from .change_ingress import ChangeIngressClient, ChangeRouteClient
from .assistant_change import AssistantChangeClient
from .memory import MemoryEngineClient, MemoryLedgerClient
from .workspace_change import WorkspaceChangeClient
from .availability import (
    AssistantDirectoryClient,
    WorkspaceDirectoryClient,
    DirectoryPublisherClient,
    AssistantEnrichmentClient,
    ToolsV2Client,
)

type Caller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

__all__ = [
    "AssistantDirectoryClient",
    "WorkspaceDirectoryClient",
    "DirectoryPublisherClient",
    "AssistantEnrichmentClient",
    "ToolsV2Client",
    "WorkspaceClient",
    "AssistantOutcomesClient",
    "WorkFailureClient",
    "ARAssistantClient",
    "AgentClient",
    "AgentV1Client",
    "AssistantClient",
    "AssistantContextClient",
    "Caller",
    "DeliveryClient",
    "ModelClient",
    "ScopedAssistantClient",
    "ScopedAssistantContextClient",
    "ToolsClient",
    "ToolsV1Client",
    "WorkClient",
    "ExecutionClient",
    "VerificationClient",
    "WorkControlClient",
    "OrchestrationClient",
    "ChangeIngressClient",
    "ChangeRouteClient",
    "AssistantChangeClient",
    "WorkspaceChangeClient",
    "MemoryLedgerClient",
    "MemoryEngineClient",
]
