"""Public shapes for routed code-change ownership and delivery."""

from __future__ import annotations

from typing import Literal, TypeAlias, TypedDict

from serafima_plugin_api import JsonObject

from .change_types import (
    AcceptInput,
    Admission,
    AdmissionKey,
    PathRule,
    ProfileRef,
    WorkRef,
    StageRef,
    CandidateRef,
    ResultRef,
    WorkViewClaimsItem,
    ChecksProfileBundle,
    ExecutionProfileBundle,
    ResultReadOutput,
)


class ChangeSourceRef(TypedDict):
    source_id: str
    policy_sha256: str
    repository_id: str
    commit_sha: str


class ChangeRouteRef(TypedDict):
    provider_instance_id: str
    route_id: str
    sha256: str


class ChangeProposalRef(TypedDict):
    provider_instance_id: str
    proposal_id: str
    sha256: str


class ChangeConversationRef(TypedDict):
    provider_instance_id: str
    conversation_id: str


class ChangeConversationOrigin(TypedDict):
    kind: Literal["conversation"]
    conversation_ref: ChangeConversationRef
    turn_id: str
    reply_to: JsonObject


class ChangeWorkspaceCommandOrigin(TypedDict):
    kind: Literal["workspace_command"]
    request_id: str
    expected_resource_revision: str
    proposal_ref: ChangeProposalRef


ChangeRouteOrigin: TypeAlias = ChangeConversationOrigin | ChangeWorkspaceCommandOrigin


class ChangeAuthority(TypedDict):
    scope: JsonObject
    scope_sha256: str
    workspace_generation: str
    assistant_generation: str


class ChangeSourcePolicy(TypedDict):
    source_id: str
    project_id: str | None
    repository_id: str
    commit_sha: str
    write_roots: list[PathRule]
    review_roots: list[PathRule]
    checks_profile: ProfileRef
    execution_profile: ProfileRef
    execution_provider_instance_id: str
    executor_sha256: str
    verifier_provider_instance_id: str
    authority: ChangeAuthority


class ChangeSourceSummary(TypedDict):
    source_ref: ChangeSourceRef
    project_id: str | None
    write_roots: list[PathRule]
    review_roots: list[PathRule]
    checks_profile_id: str
    execution_profile_id: str
    check_ids: list[str]


class ChangeSourcesInput(TypedDict):
    cursor: str | None
    limit: int


class ChangeSourcesOutput(TypedDict):
    items: list[ChangeSourceSummary]
    next_cursor: str | None


class ChangeAssistantReturn(TypedDict):
    conversation_ref: ChangeConversationRef
    reply_to: JsonObject


class ChangeWorkspaceTarget(TypedDict):
    kind: Literal["workspace_task"]
    provider_instance_id: str
    task_id: str
    conversation_ref: ChangeConversationRef


class ChangeProjectSnapshot(TypedDict):
    project: JsonObject
    resource_revision: str


class ChangeRoute(TypedDict):
    route_id: str
    key: AdmissionKey
    execution_input_sha256: str
    source_ref: ChangeSourceRef
    origin: ChangeRouteOrigin
    assistant_return: ChangeAssistantReturn
    result_target: ChangeWorkspaceTarget
    authority: ChangeAuthority
    project_snapshot: ChangeProjectSnapshot | None


class ChangeIngress(TypedDict):
    execution_input: AcceptInput
    source_ref: ChangeSourceRef
    route_ref: ChangeRouteRef


class ChangeIngressReceipt(TypedDict):
    key: AdmissionKey
    ingress_sha256: str
    admission: Admission
    route_ref: ChangeRouteRef


class ChangeIngressCancelInput(TypedDict):
    request_id: str
    key: AdmissionKey
    ingress_sha256: str
    route_ref: ChangeRouteRef
    execution_input: AcceptInput


class ChangeIngressCancelReceipt(TypedDict):
    request_id: str
    key: AdmissionKey
    ingress_sha256: str
    status: Literal["closed_before_admission", "admitted"]
    admission: Admission | None


class ChangeOutcomeRef(TypedDict):
    work_ref: WorkRef
    outcome_id: str
    sha256: str


class AssistantChangeEvent(TypedDict):
    event_id: str
    conversation_ref: ChangeConversationRef
    reply_to: JsonObject
    outcome_ref: ChangeOutcomeRef
    route_ref: ChangeRouteRef


class AssistantChangeReceipt(TypedDict):
    event_id: str
    event_sha256: str
    conversation_ref: ChangeConversationRef
    outcome_ref: ChangeOutcomeRef
    route_ref: ChangeRouteRef
    turn_id: str
    accepted_seq: int


class ChangeIngressReadOutput(TypedDict):
    ingress: ChangeIngress
    receipt: ChangeIngressReceipt
    source_policy_json: str
    checks_profile: ChecksProfileBundle
    execution_profile: ExecutionProfileBundle


class ChangeRouteReadOutput(TypedDict):
    route_ref: ChangeRouteRef
    route_json: str


class _ChangeOutcomeBase(TypedDict):
    format: Literal["change-outcome/1"]
    work_ref: WorkRef
    outcome_id: str
    route_ref: ChangeRouteRef
    ingress_sha256: str
    execution_input_sha256: str
    work_revision: str


class ChangeAcceptedOutcome(_ChangeOutcomeBase):
    kind: Literal["accepted"]
    payload: ResultReadOutput


class ChangeUnfinishedClaim(TypedDict):
    claim_id: str
    kind: Literal["review", "closure"]
    state: Literal["active", "interrupted"]
    subject_sha256: str
    packet_sha256: str | None


class ChangeUnresolvedCleanup(TypedDict):
    stage_ref: StageRef
    status: Literal["pending", "unknown"]


class ChangeTerminalSummary(TypedDict):
    work_ref: WorkRef
    revision: str
    phase: Literal["blocked", "failed", "cancelled"]
    reason: str | None
    cancel_requested: bool
    unfinished_stages: list[StageRef]
    unfinished_claims: list[ChangeUnfinishedClaim]
    unresolved_cleanup: list[ChangeUnresolvedCleanup]


class ChangeUnavailableAudit(TypedDict):
    status: Literal["unavailable"]
    reason: Literal["not_captured"]
    sha256: str
    size_bytes: int


class ChangeNonAcceptedPayload(TypedDict):
    summary: ChangeTerminalSummary
    view_audit: ChangeUnavailableAudit


class ChangeNonAcceptedOutcome(_ChangeOutcomeBase):
    kind: Literal["failed", "cancelled", "blocked_unknown"]
    payload: ChangeNonAcceptedPayload


ChangeOutcome: TypeAlias = ChangeAcceptedOutcome | ChangeNonAcceptedOutcome


class ChangeOutcomeReadOutput(TypedDict):
    outcome_ref: ChangeOutcomeRef
    outcome_json: str


class ChangeOutcomesInput(TypedDict):
    work_ref: WorkRef
    after_revision: str | None
    limit: int


class ChangeOutcomeSummary(TypedDict):
    outcome_ref: ChangeOutcomeRef
    work_revision: str


class ChangeOutcomesOutput(TypedDict):
    work_ref: WorkRef
    items: list[ChangeOutcomeSummary]
    next_after_revision: str | None


class WorkspaceChangeKnownLaunch(TypedDict):
    task_id: str
    receipt: ChangeIngressReceipt


class WorkspaceChangePendingLaunch(TypedDict):
    status: Literal["pending"]
    task_id: str
    key: AdmissionKey
    route_ref: ChangeRouteRef


WorkspaceChangeLaunchOutput: TypeAlias = (
    WorkspaceChangeKnownLaunch | WorkspaceChangePendingLaunch
)


class WorkspaceChangeAlreadyFinished(TypedDict):
    task_id: str
    status: Literal["already_finished"]
    work_ref: WorkRef
    work_revision: str


class ChangeProgressRound(TypedDict):
    round_id: str
    round_no: int
    candidate_ref: CandidateRef | None


class ChangeProgressStage(TypedDict):
    stage_ref: StageRef
    step: Literal[
        "baseline", "edit", "candidate_checks", "repair", "probe_bad", "probe_good"
    ]
    round_id: str | None
    state: (
        Literal[
            "admitted",
            "running",
            "stopping",
            "reported",
            "unknown",
            "cancelled_before_start",
        ]
        | None
    )


class ChangeProgressCleanup(TypedDict):
    stage_ref: StageRef
    status: Literal["pending", "known", "unknown"]


class ChangeProgressView(TypedDict):
    work_ref: WorkRef
    revision: str
    phase: Literal[
        "queued",
        "active",
        "checking",
        "repairing",
        "blocked",
        "accepted",
        "failed",
        "cancelled",
    ]
    step: Literal[
        "baseline", "edit", "checks", "review", "repair", "proofs", "closure", "accept"
    ]
    reason: str | None
    resume_step: (
        Literal[
            "baseline",
            "edit",
            "checks",
            "review",
            "repair",
            "proofs",
            "closure",
            "accept",
        ]
        | None
    )
    cancel_requested: bool
    rounds: list[ChangeProgressRound]
    stages: list[ChangeProgressStage]
    claims: list[WorkViewClaimsItem]
    cleanup: list[ChangeProgressCleanup]
    result_ref: ResultRef | None
