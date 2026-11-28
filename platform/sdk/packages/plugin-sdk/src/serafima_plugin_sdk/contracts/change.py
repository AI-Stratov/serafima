from __future__ import annotations

from serafima_plugin_api import JsonObject

from ._change_validation import finalize
from . import _change_shapes
from .change_execution import parse_change_json
from ._change_validation import require


def validate_task(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_task(value, where), where)


def validate_plan(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_plan(value, where), where)


def validate_accept_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_accept_input(value, where), where)


def validate_admission(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_admission(value, where), where)


def validate_lookup_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_lookup_input(value, where), where)


def validate_lookup_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_lookup_output(value, where), where)


def validate_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_read_input(value, where), where)


def validate_work_view(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_work_view(value, where), where)


def validate_ready_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_ready_input(value, where), where)


def validate_ready_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_ready_output(value, where), where)


def validate_apply_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_apply_input(value, where), where)


def validate_control_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_control_input(value, where), where)


def validate_action_receipt(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_action_receipt(value, where), where)


def validate_candidate_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_candidate_ref(value, where), where)


def validate_candidate(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_candidate(value, where), where)


def validate_candidate_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_candidate_read_input(value, where), where)


def validate_candidate_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_candidate_read_output(value, where), where)


def validate_evidence_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_evidence_ref(value, where), where)


def validate_evidence_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_evidence_read_input(value, where), where)


def validate_evidence_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_evidence_read_output(value, where), where)


def validate_review_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_review_ref(value, where), where)


def validate_review(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_review(value, where), where)


def validate_review_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_review_output(value, where), where)


def validate_closure_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_closure_ref(value, where), where)


def validate_closure(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_closure(value, where), where)


def validate_closure_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_closure_output(value, where), where)


def validate_author_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_author_output(value, where), where)


def validate_author_closure(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_author_closure(value, where), where)


def validate_closure_manifest(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_closure_manifest(value, where), where)


def validate_packet(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_packet(value, where), where)


def validate_packet_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_packet_read_input(value, where), where)


def validate_packet_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_packet_read_output(value, where), where)


def validate_result_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_result_ref(value, where), where)


def validate_result_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_result_read_input(value, where), where)


def validate_result_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_result_read_output(value, where), where)


def validate_change_result(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_change_result(value, where), where)


def validate_artifact_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_artifact_read_input(value, where), where)


def validate_artifact_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_artifact_read_output(value, where), where)


def validate_verification_packet_input(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(
        _change_shapes._shape_verification_packet_input(value, where), where
    )


def validate_verification_review_input(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(
        _change_shapes._shape_verification_review_input(value, where), where
    )


def validate_verification_review_output(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(
        _change_shapes._shape_verification_review_output(value, where), where
    )


def validate_verification_closure_input(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(
        _change_shapes._shape_verification_closure_input(value, where), where
    )


def validate_verification_closure_output(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(
        _change_shapes._shape_verification_closure_output(value, where), where
    )


def validate_admission_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_admission_read_input(value, where), where)


def validate_admission_read_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_admission_read_output(value, where), where)


def decode_author_output(raw: bytes) -> JsonObject:
    require(
        isinstance(raw, bytes) and len(raw) <= 262144,
        "author output",
        "author output byte limit",
    )
    return validate_author_output(parse_change_json(raw))
