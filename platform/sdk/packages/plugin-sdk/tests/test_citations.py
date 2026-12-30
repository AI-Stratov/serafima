from __future__ import annotations

from serafima_plugin_sdk.citations import extract_references, verify_groundedness


def test_extract_and_verify_grounded_references() -> None:
    text = (
        "Проверено в [src:rule:online-migrations] и https://git.example/org/app/-/merge_requests/42 "
        "по задаче APP-101 (!42)."
    )
    refs = extract_references(text)
    assert "rule:online-migrations" in refs
    assert "https://git.example/org/app/-/merge_requests/42" in refs
    assert "APP-101" in refs
    assert "!42" in refs

    report = verify_groundedness(
        text,
        [
            "rule:online-migrations",
            "https://git.example/org/app/-/merge_requests/42/",
            "Связано с APP-101",
            "MR !42 в review",
        ],
    )
    assert report.passed is True
    assert report.grounded_ratio == 1.0
    assert report.ungrounded == ()


def test_ungrounded_url_and_issue_are_detected_and_sanitized() -> None:
    text = "См. https://evil.example/fake и задачу FAKE-999, а также APP-12."
    report = verify_groundedness(
        text,
        ["Контекст по задаче APP-12"],
        strip_ungrounded_urls=True,
    )
    assert report.passed is False
    assert "APP-12" in report.verified
    assert "https://evil.example/fake" in report.ungrounded
    assert "FAKE-999" in report.ungrounded
    assert "[unverified-link]" in report.sanitized_text
    assert "evil.example" not in report.sanitized_text


def test_text_without_citations_passes() -> None:
    report = verify_groundedness("Обычный ответ без ссылок.", [])
    assert report.passed is True
    assert report.has_citations is False
    assert report.grounded_ratio == 1.0
    assert report.sanitized_text == "Обычный ответ без ссылок."

    strict = verify_groundedness("Факт без ссылки.", [], require_citations=True)
    assert strict.passed is False
    assert strict.has_citations is False
    assert strict.grounded_ratio == 0.0


def test_boundary_matching_and_url_query_preserved() -> None:
    report = verify_groundedness(
        "См. !1, APP-1 и https://git.example/item?id=1.",
        ["MR !10", "Задача APP-10", "https://git.example/item?id=2"],
    )
    assert report.passed is False
    assert set(report.ungrounded) == {
        "!1",
        "APP-1",
        "https://git.example/item?id=1",
    }


def test_technical_standards_are_not_treated_as_issue_citations() -> None:
    text = "Ответ в UTF-8, хэш SHA-256, формат ISO-8601, шифр AES-256."
    assert extract_references(text) == []
    assert verify_groundedness(text, []).passed is True
    assert extract_references("Задача APP-101 в UTF-8 и TLS-1.") == ["APP-101"]
