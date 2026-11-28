from __future__ import annotations

import re

_GAPS = {
    "missing_source": "исходник не получен",
    "ambiguous_source": "получены разные варианты исходника",
    "source_identity_mismatch": "исходник не совпал с проектом или ревизией MR",
    "source_unavailable": "исходник недоступен",
    "source_hash_mismatch": "не совпала контрольная сумма исходника",
    "binary_source": "нетекстовый файл",
    "non_utf8_source": "текст не в UTF-8",
    "lfs_pointer": "получен указатель Git LFS без содержимого файла",
    "context_budget": "файл не вошёл в объём этого анализа",
    "non_text_change": "изменение без текстового diff",
    "duplicate_changed_file": "список изменений неоднозначен",
    "revision_changed": "MR изменился до анализа",
    "analysis_unavailable": "модель не завершила анализ файла",
    "diff_complexity": "точное сравнение файла превышает объём этого прогона",
}

_STATUSES = {
    "success": "пройден",
    "failed": "не пройден",
    "canceled": "отменён",
    "skipped": "пропущен",
    "running": "выполняется",
    "pending": "ожидает",
    "created": "создан",
    "preparing": "подготавливается",
    "waiting_for_resource": "ожидает ресурс",
    "manual": "нужен запуск вручную",
    "scheduled": "запланирован",
}


def _plain(value: str) -> str:
    return (
        value.replace("\r", " ")
        .replace("\n", " ")
        .replace("`", "'")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _block(value: str) -> str:
    return "\n".join("> " + line for line in value.split("\n"))


def _code(value: str) -> str:
    fence = "`" * max(
        3, max((len(item.group()) + 1 for item in re.finditer(r"`+", value)), default=0)
    )
    return f"{fence}\n{value}\n{fence}"


def _limitation(value: str) -> str:
    known = {
        "file_list_incomplete": "GitLab не подтвердил полный список изменённых файлов.",
        "diff_flags_unavailable": "GitLab не сообщил признаки полноты diff; использованы доступные исходники.",
        "revision_changed_during_collection": "MR изменился во время сбора исходников.",
    }
    if value in known:
        return known[value]
    side, separator, rest = value.partition(":")
    path, end, status = rest.rpartition(":")
    reasons = {
        "missing_source_project": "проект исходной ветки недоступен",
        "project_unavailable": "проект исходной ветки недоступен",
        "access_denied": "недостаточно прав на исходник",
        "not_found": "исходник не найден",
        "response_too_large": "исходник превышает объём этого прогона",
    }
    if separator and end and side in {"old", "new"} and status in reasons:
        label = "до изменения" if side == "old" else "после изменения"
        return f"`{_plain(path)}` ({label}): {reasons[status]}."
    return _plain(value)


def render_report(report: dict) -> str:
    revision = report["revision"]
    lines = [
        f"**{report['assessment']}**",
        "",
        f"MR: [{_plain(report['title'])}]({report['web_url']})",
        f"Ревизия: `{revision['head_sha']}`, diff version {revision['version_id']}.",
        f"База: `{revision['base_sha']}`; target при создании diff: `{revision['start_sha']}`.",
    ]
    findings = report["findings"]
    for number, finding in enumerate(findings, 1):
        lines.extend(
            [
                "",
                f"### {number}. {finding['severity']}: {_plain(finding['title'])}",
                "",
                _block(finding["explanation"]),
                "",
                f"Источник: [{_plain(finding['path'])}:{finding['start_line']}-{finding['end_line']}]({finding['source_url']}), {'до изменения' if finding['side'] == 'old' else 'после изменения'}.",
                "",
                _code(finding["quote"]),
                "",
                "Предложение: " + _plain(finding["suggestion"]),
            ]
        )
    coverage = report["coverage"]
    lines.extend(["", "**Что проверено**", ""])
    if coverage["reviewed_files"]:
        for item in coverage["reviewed_files"]:
            path = item["old_path"] if item["deleted_file"] else item["new_path"]
            lines.append(f"- `{_plain(path)}`")
    else:
        lines.append("Изменённые текстовые файлы не были проверены моделью.")
    gaps = coverage["not_reviewed_files"]
    limitations = report["limitations"]
    if gaps or limitations or not coverage["files_complete"]:
        lines.extend(["", "**Чего не видела**", ""])
        for gap in gaps:
            lines.append(
                f"- `{_plain(gap['path'])}`: {_GAPS.get(gap['reason'], 'не удалось проверить файл')}."
            )
        if not coverage["files_complete"]:
            lines.append("- GitLab не подтвердил полный список изменённых файлов.")
        for limitation in limitations:
            if limitation != "file_list_incomplete" or coverage["files_complete"]:
                lines.append("- " + _limitation(limitation))
    pipelines = report["pipelines"]
    if pipelines:
        lines.extend(["", "**Наблюдённый CI**", ""])
        for pipeline in pipelines:
            project = pipeline["project_id"]
            kind = (
                "source HEAD"
                if pipeline["sha"] == revision["head_sha"]
                else "другая ревизия, включая возможный merged-result"
            )
            lines.append(
                f"- Проект {project}, пайплайн {pipeline['id']}: {_STATUSES.get(pipeline['status'], 'статус не распознан')}, SHA `{pipeline['sha']}` ({kind})."
            )
    else:
        lines.extend(["", "CI: пайплайны для этого MR не найдены."])
    lines.extend(
        [
            "",
            "Тесты не запускались. В отчёт включены только замечания с проверенной привязкой и поддержкой отдельного модельного ревью. Это не гарантия отсутствия других ошибок.",
        ]
    )
    if report["previous_report_id"]:
        lines.extend(
            [
                "",
                "Учтено предыдущее ревью. Неповторившееся замечание не считается автоматически исправленным.",
            ]
        )
    return "\n".join(lines)
