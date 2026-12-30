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
    assert report.grounded_ratio == 1.0
    assert report.sanitized_text == "Обычный ответ без ссылок."
