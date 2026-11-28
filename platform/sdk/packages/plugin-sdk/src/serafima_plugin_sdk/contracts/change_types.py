from __future__ import annotations

from typing import Literal, TypedDict, TypeAlias
from serafima_plugin_api import JsonObject

Id: TypeAlias = str

Sha256: TypeAlias = str

GitSha: TypeAlias = str

Path: TypeAlias = str


class Source(TypedDict):
    repository_id: Id
    commit_sha: GitSha


class WorkRef(TypedDict):
    provider_instance_id: str
    work_id: Id


class AdmissionKey(TypedDict):
    issuer_instance_id: str
    launch_id: Sha256


class Admission(TypedDict):
    key: AdmissionKey
    work_ref: WorkRef
    intent_sha256: Sha256


class CandidateRef(TypedDict):
    work_ref: WorkRef
    round_id: Id
    sha256: Sha256


class ReviewRef(TypedDict):
    work_ref: WorkRef
    review_id: Id
    sha256: Sha256


class ClosureRef(TypedDict):
    work_ref: WorkRef
    closure_id: Id
    sha256: Sha256


class EvidenceRef(TypedDict):
    work_ref: WorkRef
    stage_id: Id
    report_sha256: Sha256


class ResultRef(TypedDict):
    work_ref: WorkRef
    result_id: Id
    sha256: Sha256


class StageRef(TypedDict):
    work_ref: WorkRef
    stage_id: Id


class ProfileRef(TypedDict):
    id: Id
    sha256: Sha256


class PathRule(TypedDict):
    path: Path
    recursive: bool


class TaskCriterion(TypedDict):
    id: Id
    description: str
    check_ids: list[Id]


class Task(TypedDict):
    write_paths: list[PathRule]
    review_paths: list[PathRule]
    criteria: list[TaskCriterion]
    guarantees: list[TaskCriterion]
    checks_profile_id: Id
    execution_profile_id: Id


class LaunchSnapshotContextSnapshotResourceRefsItem(TypedDict):
    uri: str
    revision: GitSha


class LaunchSnapshotContextSnapshot(TypedDict):
    project_ref: None
    project_resource_revision: None
    context_text: str
    resource_refs: list[LaunchSnapshotContextSnapshotResourceRefsItem]


class LaunchSnapshot(TypedDict):
    launch_id: Sha256
    origin: None
    goal: str
    context_snapshot: LaunchSnapshotContextSnapshot
    result_target: None


class AcceptInput(TypedDict):
    key: AdmissionKey
    snapshot: LaunchSnapshot
    task: Task


class Step(TypedDict):
    id: Id
    argv: list[str]
    cwd: str
    timeout_seconds: int


class Check(TypedDict):
    id: Id
    argv: list[str]
    cwd: str
    timeout_seconds: int
    required: bool
    case_adapter: Literal["unittest.v1"] | None


class ChecksProfile(TypedDict):
    id: Id
    env: dict[str, str]
    prepare: list[Step]
    checks: list[Check]
    test_paths: list[PathRule]
    tooling_paths: list[PathRule]


class ExecutionProfile(TypedDict):
    id: Id
    image_digest: str
    network: Literal["none", "registries"]
    registry_rules: list[str]
    cpu_millis: int
    memory_mib: int
    pids: int
    edit_seconds: int
    checks_seconds: int
    probe_seconds: int


class ChecksProfileBundle(TypedDict):
    ref: ProfileRef
    definition: ChecksProfile


class ExecutionProfileBundle(TypedDict):
    ref: ProfileRef
    definition: ExecutionProfile


class ProfilesInput(TypedDict):
    checks_profile_id: Id
    execution_profile_id: Id


class ProfilesOutput(TypedDict):
    checks_profile: ChecksProfileBundle
    execution_profile: ExecutionProfileBundle


class Plan(TypedDict):
    recipe: Literal["code-change.v1"]
    recipe_sha256: Sha256
    goal: str
    context_text: str
    source: Source
    task: Task
    checks_profile: ChecksProfileBundle
    execution_profile: ExecutionProfileBundle
    max_edit_rounds: Literal[2]
    max_full_reviews: Literal[1]
    max_closures: Literal[1]


class ArtifactRef(TypedDict):
    runner_id: Id
    ledger_id: Id
    sha256: Sha256
    size_bytes: int
    media_type: Literal["application/x-git-bundle", "application/json", "text/plain"]


class Candidate(TypedDict):
    source: Source
    input_candidate_sha256: Sha256 | None
    commit_sha: GitSha
    tree_sha: GitSha
    bundle_ref: ArtifactRef
    changed_paths: list[Path]


class Checkpoint(TypedDict):
    source: Source
    input_candidate_sha256: Sha256 | None
    bundle_ref: ArtifactRef | None
    held: bool
    reason: str


class ReviewCriterion(TypedDict):
    id: str
    status: Literal["pass", "fail", "unknown"]
    evidence_ids: list[str]


class FindingVariant0(TypedDict):
    id: str
    priority: Literal["P0", "P1", "P2", "P3"]
    side: Literal["base", "candidate"]
    path: Path
    start: int
    end: int
    problem: str
    required_change: str
    guarantee_ids: list[Id]
    criterion_ids: list[str]
    proof_mode: Literal["paired_probe", "paired_check", "source_review"]
    check_id: Id | None


class FindingVariant1(TypedDict):
    id: str
    priority: Literal["P0", "P1", "P2", "P3"]
    side: None
    path: None
    start: None
    end: None
    problem: str
    required_change: str
    guarantee_ids: list[Id]
    criterion_ids: list[str]
    proof_mode: Literal["paired_probe", "paired_check", "source_review"]
    check_id: Id | None


Finding: TypeAlias = FindingVariant0 | FindingVariant1


class PackageIdentity(TypedDict):
    distribution: str
    version: str
    root_package: str
    source_kind: Literal["installed", "editable"]
    code_sha256: Sha256
    wheel_sha256: Sha256 | None


class ReviewOutput(TypedDict):
    criteria: list[ReviewCriterion]
    findings: list[Finding]
    verdict: Literal["accept", "revise", "unknown"]
    explanation: str


class ReviewTraceRef(TypedDict):
    run_id: str
    call_id: str


class Review(TypedDict):
    review_id: Id
    plan_sha256: Sha256
    candidate_ref: CandidateRef
    packet_sha256: Sha256
    verifier_artifact: PackageIdentity
    trace_ref: ReviewTraceRef
    criteria: list[ReviewCriterion]
    findings: list[Finding]
    verdict: Literal["accept", "revise", "unknown"]
    explanation: str


class ProbeSpec(TypedDict):
    finding_id: str
    probe_id: Id
    argv: list[str]
    cwd: str
    overlay_paths: list[Path]
    expected_case_id: str


class AuthorClosureItem(TypedDict):
    finding_id: str
    disposition: Literal["fixed", "disputed"]
    explanation: str
    changed_paths: list[Path]
    removed_conditions: list[str]
    guarantee_ids: list[Id]
    probe_specs: list[ProbeSpec]


class AuthorClosure(TypedDict):
    items: list[AuthorClosureItem]


class AuthorOutput(TypedDict):
    summary: str
    closure: AuthorClosure | None


class ClosureManifestItemsItem(TypedDict):
    finding_id: str
    disposition: Literal["fixed", "disputed"]
    explanation: str
    changed_paths: list[Path]
    removed_conditions: list[str]
    guarantee_ids: list[Id]
    proof_refs: list[EvidenceRef]


class ClosureManifest(TypedDict):
    from_candidate_ref: CandidateRef
    to_candidate_ref: CandidateRef
    items: list[ClosureManifestItemsItem]


class ClosureOutputItemsItem(TypedDict):
    finding_id: str
    status: Literal["pass", "fail", "unknown"]
    evidence_ids: list[str]


class ClosureOutput(TypedDict):
    items: list[ClosureOutputItemsItem]
    criteria: list[ReviewCriterion]
    new_scope_risk: bool
    verdict: Literal["pass", "fail", "unknown"]
    explanation: str


class ClosureTraceRef(TypedDict):
    run_id: str
    call_id: str


class ClosureItemsItem(TypedDict):
    finding_id: str
    status: Literal["pass", "fail", "unknown"]
    evidence_ids: list[str]


class Closure(TypedDict):
    closure_id: Id
    review_ref: ReviewRef
    from_candidate_ref: CandidateRef
    to_candidate_ref: CandidateRef
    packet_sha256: Sha256
    manifest_sha256: Sha256
    verifier_artifact: PackageIdentity
    trace_ref: ClosureTraceRef
    proof_report_refs: list[EvidenceRef]
    items: list[ClosureItemsItem]
    criteria: list[ReviewCriterion]
    new_scope_risk: bool
    verdict: Literal["pass", "fail", "unknown"]
    explanation: str


class PacketItem(TypedDict):
    id: str
    kind: Literal["plan", "diff", "source", "check", "proof", "author"]
    sha256: Sha256
    text: str


class Packet(TypedDict):
    plan_sha256: Sha256
    candidate_refs: list[CandidateRef]
    items: list[PacketItem]


class CasesCasesItem(TypedDict):
    id: str
    status: Literal["pass", "fail", "skipped"]
    category: Literal["assertion", "infrastructure"] | None


class Cases(TypedDict):
    version: Literal[1]
    cases: list[CasesCasesItem]


class StepResult(TypedDict):
    id: Id
    status: Literal["pass", "fail", "unknown", "skipped"]
    exit_code: int | None
    log_ref: ArtifactRef


class CheckResult(TypedDict):
    id: Id
    status: Literal["pass", "fail", "unknown", "skipped"]
    exit_code: int | None
    log_ref: ArtifactRef
    required: bool
    cases_ref: ArtifactRef | None


class CheckReport(TypedDict):
    source: Source
    tree_sha: GitSha
    checks_profile_ref: ProfileRef
    execution_profile_ref: ProfileRef
    executor_sha256: Sha256
    prepare: list[StepResult]
    checks: list[CheckResult]
    source_inventories: list[ArtifactRef]
    all_required_passed: bool


class ProbeReport(TypedDict):
    finding_id: str
    probe_id: Id
    source: Source
    tree_sha: GitSha
    overlay_sha256: Sha256
    executor_sha256: Sha256
    source_inventories: list[ArtifactRef]
    prepare: list[StepResult]
    argv: list[str]
    expected_case_id: str
    checks_profile_ref: ProfileRef
    execution_profile_ref: ProfileRef
    status: Literal["pass", "expected_failure", "unknown"]
    cases_ref: ArtifactRef | None
    log_ref: ArtifactRef


class InventoryFilesItemVariant0(TypedDict):
    path: Path
    kind: Literal["file", "symlink"]
    executable: bool
    size_bytes: int
    sha256: Sha256


class InventoryFilesItemVariant1(TypedDict):
    path: Path
    kind: Literal["gitlink"]
    object_sha: GitSha


class Inventory(TypedDict):
    phase: Literal["before_prepare", "after_prepare", "before_check", "after_check"]
    check_id: Id | None
    expected_tree_sha: GitSha
    overlay_sha256: Sha256 | None
    files: list[InventoryFilesItemVariant0 | InventoryFilesItemVariant1]


class Report(TypedDict):
    outcome: Literal["done", "incomplete", "failed", "cancelled"]
    source: Source
    summary: str
    candidate: Candidate | None
    checks: CheckReport | None
    probe: ProbeReport | None
    closure: AuthorClosure | None
    checkpoint: Checkpoint | None
    artifact_refs: list[ArtifactRef]


class SourceInput(TypedDict):
    source: Source
    candidate: Candidate | None


class RepairInput(TypedDict):
    previous_candidate_ref: CandidateRef
    previous_candidate: Candidate
    review: Review
    failed_checks: list[CheckResult]
    required_findings: list[str]


class JobSpecVariant0Input(TypedDict):
    source_input: SourceInput
    goal: str
    context_text: str
    task: Task
    checks_profile_ref: ProfileRef
    execution_profile_ref: ProfileRef
    feedback: RepairInput | None


class JobSpecVariant0(TypedDict):
    recipe: Literal["code-change.v1"]
    stage_id: Id
    plan_sha256: Sha256
    kind: Literal["edit"]
    input: JobSpecVariant0Input


class JobSpecVariant1Input(TypedDict):
    source_input: SourceInput
    checks_profile_ref: ProfileRef
    execution_profile_ref: ProfileRef


class JobSpecVariant1(TypedDict):
    recipe: Literal["code-change.v1"]
    stage_id: Id
    plan_sha256: Sha256
    kind: Literal["checks"]
    input: JobSpecVariant1Input


class JobSpecVariant2Input(TypedDict):
    source_input: SourceInput
    checks_profile_ref: ProfileRef
    execution_profile_ref: ProfileRef
    probe_spec: ProbeSpec
    overlay_candidate: Candidate


class JobSpecVariant2(TypedDict):
    recipe: Literal["code-change.v1"]
    stage_id: Id
    plan_sha256: Sha256
    kind: Literal["probe"]
    input: JobSpecVariant2Input


JobSpec: TypeAlias = JobSpecVariant0 | JobSpecVariant1 | JobSpecVariant2


class JobKey(TypedDict):
    issuer_instance_id: Id
    job_id: Id


class JobRef(TypedDict):
    runner_id: Id
    ledger_id: Id
    key: JobKey
    job_sha256: Sha256


class ExecutionSnapshot(TypedDict):
    job_ref: JobRef
    seq: int
    state: Literal[
        "admitted",
        "running",
        "stopping",
        "reported",
        "unknown",
        "cancelled_before_start",
    ]
    cancel_requested: bool
    report: Report | None
    report_sha256: Sha256 | None
    report_acked: bool
    cleanup: Literal["not_requested", "pending", "done", "unknown"]


class ExecutionSubmitInput(TypedDict):
    stage_ref: StageRef
    spec: JobSpec


class ExecutionAdmission(TypedDict):
    job_ref: JobRef
    admission: Literal["accepted", "cancelled"]


class ExecutionReadInput(TypedDict):
    job_ref: JobRef


class ExecutionReleaseInput(TypedDict):
    job_ref: JobRef
    report_sha256: Sha256


class ExecutionReleaseOutput(TypedDict):
    job_ref: JobRef
    cleanup: Literal["done"]


class ExecutionCancelOutput(TypedDict):
    job_ref: JobRef
    cancel_requested: bool


class WireHelloInput(TypedDict):
    pass


class WireHelloOutput(TypedDict):
    runner_id: Id
    ledger_id: Id
    capacity: Literal[1]
    recipes: list[str]
    artifact_api: Literal[1]


class WireSubmitInput(TypedDict):
    key: JobKey
    spec: JobSpec


class WireLookupInput(TypedDict):
    key: JobKey


class WireLookupOutputVariant0(TypedDict):
    status: Literal["not_found"]


class WireLookupOutputVariant1(TypedDict):
    status: Literal["found"]
    snapshot: ExecutionSnapshot


WireLookupOutput: TypeAlias = WireLookupOutputVariant0 | WireLookupOutputVariant1


class WireCancelInput(TypedDict):
    key: JobKey
    job_sha256: Sha256


class WireAckOutput(TypedDict):
    job_ref: JobRef
    report_sha256: Sha256
    report_acked: Literal[True]


class WireArtifactInput(TypedDict):
    job_ref: JobRef
    artifact_ref: ArtifactRef
    offset: int
    max_bytes: int


class ExecutionArtifactInput(TypedDict):
    stage_ref: StageRef
    artifact_ref: ArtifactRef
    offset: int
    max_bytes: int


class ArtifactChunk(TypedDict):
    artifact_ref: ArtifactRef
    offset: int
    data_base64: str
    eof: bool


class WireError(TypedDict):
    code: Literal[
        "bad_request",
        "incompatible",
        "unsupported_recipe",
        "busy",
        "job_conflict",
        "job_not_found",
        "identity_mismatch",
        "report_conflict",
        "not_terminal",
        "source_unavailable",
        "store_error",
        "internal_error",
        "profile_mismatch",
        "artifact_invalid",
        "artifact_unavailable",
        "artifact_not_retained",
    ]
    message: str
    details: JsonObject | None


class LookupInput(TypedDict):
    key: AdmissionKey


class LookupOutputVariant0(TypedDict):
    status: Literal["not_found"]


class LookupOutputVariant1(TypedDict):
    status: Literal["found"]
    admission: Admission


LookupOutput: TypeAlias = LookupOutputVariant0 | LookupOutputVariant1


class ReadInput(TypedDict):
    work_ref: WorkRef


class CandidateReadInput(TypedDict):
    candidate_ref: CandidateRef


class CandidateReadOutput(TypedDict):
    candidate_ref: CandidateRef
    descriptor: Candidate
    summary: str
    author_closure: AuthorClosure | None


class EvidenceReadInput(TypedDict):
    evidence_ref: EvidenceRef


class EvidenceReadOutput(TypedDict):
    evidence_ref: EvidenceRef
    spec: JobSpec
    report: Report


class PacketReadInput(TypedDict):
    work_ref: WorkRef
    claim_id: Id


class PacketReadOutput(TypedDict):
    packet_sha256: Sha256
    packet: Packet


class ArtifactReadInput(TypedDict):
    work_ref: WorkRef
    sha256: Sha256
    offset: int
    max_bytes: int


class ArtifactReadOutput(TypedDict):
    sha256: Sha256
    offset: int
    data_base64: str
    eof: bool


class ChangeResult(TypedDict):
    base_commit: GitSha
    candidate_ref: CandidateRef
    check_report_ref: EvidenceRef
    review_ref: ReviewRef
    closure_ref: ClosureRef | None
    advisories: list[str]


class ResultReadInput(TypedDict):
    accepted_result_ref: ResultRef


class ResultReadOutput(TypedDict):
    accepted_result_ref: ResultRef
    text: str
    goal: str
    change_result: ChangeResult


class WorkViewRoundsItem(TypedDict):
    round_id: Id
    round_no: int
    input_candidate_ref: CandidateRef | None
    editor_stage_id: Id
    candidate_ref: CandidateRef | None


class WorkViewStagesItem(TypedDict):
    stage_id: Id
    step: Literal[
        "baseline", "edit", "candidate_checks", "repair", "probe_bad", "probe_good"
    ]
    round_id: Id | None
    spec: JobSpec
    spec_sha256: Sha256
    job_ref: JobRef | None
    snapshot: ExecutionSnapshot | None


class WorkViewClaimsItem(TypedDict):
    claim_id: Id
    kind: Literal["review", "closure"]
    state: Literal["active", "interrupted", "finished"]
    subject_sha256: Sha256
    packet_sha256: Sha256 | None


class WorkViewCleanupItem(TypedDict):
    stage_id: Id
    status: Literal["pending", "known", "unknown"]
    receipt: ExecutionReleaseOutput | None
    error: str | None


class WorkView(TypedDict):
    work_ref: WorkRef
    revision: Revision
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
    cancel_requested: bool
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
    plan: Plan | None
    plan_sha256: Sha256 | None
    rounds: list[WorkViewRoundsItem]
    stages: list[WorkViewStagesItem]
    claims: list[WorkViewClaimsItem]
    review: Review | None
    closure: Closure | None
    closure_manifest: ClosureManifest | None
    result_ref: ResultRef | None
    cleanup: list[WorkViewCleanupItem]


class ReadyInput(TypedDict):
    after_id: Id | None
    limit: int


class ReadyOutput(TypedDict):
    items: list[WorkRef]
    next_after_id: Id | None


class ApplyInputChangeVariant0(TypedDict):
    kind: Literal["prepare"]
    plan: Plan


class ApplyInputChangeVariant1(TypedDict):
    kind: Literal["stage.allocate"]
    stage_id: Id
    step: Literal[
        "baseline", "edit", "candidate_checks", "repair", "probe_bad", "probe_good"
    ]
    round_id: Id | None
    round_no: int | None
    spec: JobSpec


class ApplyInputChangeVariant2(TypedDict):
    kind: Literal["stage.observe"]
    stage_id: Id
    job_ref: JobRef
    snapshot: ExecutionSnapshot


class ApplyInputChangeVariant3(TypedDict):
    kind: Literal["candidate.capture"]
    round_id: Id
    descriptor: Candidate
    summary: str
    author_closure: AuthorClosure | None


class ApplyInputChangeVariant4(TypedDict):
    kind: Literal["verify.begin"]
    claim_id: Id
    verify_kind: Literal["review", "closure"]
    subject_sha256: Sha256


class ApplyInputChangeVariant5(TypedDict):
    kind: Literal["verify.packet"]
    claim_id: Id
    packet: Packet


class ApplyInputChangeVariant6OutputVariant0(TypedDict):
    packet: Packet
    review: Review


class ApplyInputChangeVariant6OutputVariant1(TypedDict):
    packet: Packet
    closure: Closure


class ApplyInputChangeVariant6(TypedDict):
    kind: Literal["verify.finish"]
    claim_id: Id
    output: (
        ApplyInputChangeVariant6OutputVariant0 | ApplyInputChangeVariant6OutputVariant1
    )


class ApplyInputChangeVariant7(TypedDict):
    kind: Literal["verify.abandon"]
    claim_id: Id
    reason: str


class ApplyInputChangeVariant8(TypedDict):
    kind: Literal["closure.bind"]
    manifest: ClosureManifest


class ApplyInputChangeVariant9(TypedDict):
    kind: Literal["accept"]
    candidate_ref: CandidateRef
    check_report_ref: EvidenceRef
    review_ref: ReviewRef
    closure_ref: ClosureRef | None


class ApplyInputChangeVariant10(TypedDict):
    kind: Literal["block"]
    reason: str
    resume_step: Literal[
        "baseline", "edit", "checks", "review", "repair", "proofs", "closure", "accept"
    ]


class ApplyInputChangeVariant11(TypedDict):
    kind: Literal["fail"]
    reason: str


class ApplyInputChangeVariant12(TypedDict):
    kind: Literal["finish_cancel"]


class ApplyInput(TypedDict):
    work_ref: WorkRef
    action_id: str
    expected_revision: Revision
    change: (
        ApplyInputChangeVariant0
        | ApplyInputChangeVariant1
        | ApplyInputChangeVariant2
        | ApplyInputChangeVariant3
        | ApplyInputChangeVariant4
        | ApplyInputChangeVariant5
        | ApplyInputChangeVariant6
        | ApplyInputChangeVariant7
        | ApplyInputChangeVariant8
        | ApplyInputChangeVariant9
        | ApplyInputChangeVariant10
        | ApplyInputChangeVariant11
        | ApplyInputChangeVariant12
    )


class ControlInput(TypedDict):
    work_ref: WorkRef
    request_id: str
    expected_revision: Revision


class ActionReceipt(TypedDict):
    action_id: str
    before_revision: Revision
    resource_revision: Revision
    changed: bool
    result: WorkView


class VerificationPacketInput(TypedDict):
    work_ref: WorkRef
    claim_id: Id


class VerificationReviewInput(TypedDict):
    work_ref: WorkRef
    claim_id: Id
    candidate_ref: CandidateRef


class VerificationReviewOutput(TypedDict):
    packet: Packet
    review: Review


class VerificationClosureInput(TypedDict):
    work_ref: WorkRef
    claim_id: Id
    review_ref: ReviewRef
    to_candidate_ref: CandidateRef
    manifest: ClosureManifest


class VerificationClosureOutput(TypedDict):
    packet: Packet
    closure: Closure


Revision: TypeAlias = str


class AdmissionReadInput(TypedDict):
    work_ref: WorkRef


class AdmissionReadOutput(TypedDict):
    admission: Admission
    input: AcceptInput
