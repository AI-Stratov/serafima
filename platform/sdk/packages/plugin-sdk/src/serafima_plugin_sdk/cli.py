from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from serafima_plugin_api import ConfigError

from .build import build_project
from .check import check_installed, check_project
from .scaffold import init_plugin


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ConfigError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="serafima-plugin",
        description="Проверка, тесты, сборка и генерация plugin-пакетов Серафимы",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="проверить проект без open")
    check.add_argument("project", nargs="?", help="каталог проекта с pyproject.toml")
    check.add_argument(
        "--installed",
        metavar="FACTORY",
        help="factory module:attr установленного пакета",
    )
    check.add_argument("--distribution", metavar="NAME", help="имя distribution")
    check.set_defaults(handler=_cmd_check)

    test = commands.add_parser("test", help="запустить pytest проекта")
    test.add_argument("project", help="каталог проекта")
    test.set_defaults(handler=_cmd_test)

    build = commands.add_parser("build", help="собрать wheel и проверить его")
    build.add_argument("project", help="каталог проекта")
    build.add_argument("--poetry", required=True, help="абсолютный путь к Poetry")
    build.set_defaults(handler=_cmd_build)

    init = commands.add_parser("init", help="сгенерировать плагин из шаблона")
    init.add_argument("name", help="имя distribution, например serafima-example-strip")
    init.add_argument("--package", required=True, help="имя python-пакета")
    init.add_argument("--plugin-id", required=True, help="идентификатор плагина")
    init.add_argument("--title", required=True, help="человекочитаемое название")
    init.add_argument(
        "--template",
        default="service",
        choices=("service", "managed-ui"),
        help="вариант шаблона",
    )
    init.add_argument("--source", required=True, help="локальный каталог шаблона")
    init.add_argument(
        "--output-dir", required=True, help="родительский каталог для нового проекта"
    )
    init.set_defaults(handler=_cmd_init)
    return parser


def _cmd_check(args: argparse.Namespace) -> int:
    if args.installed is not None:
        if args.project is not None or args.distribution is None:
            raise ConfigError(
                "укажите --distribution с --installed и не задавайте путь проекта"
            )
        identity = check_installed(args.installed, args.distribution)
    else:
        if args.project is None:
            raise ConfigError("укажите путь проекта или --installed с --distribution")
        if args.distribution is not None:
            raise ConfigError("--distribution используется только с --installed")
        identity = check_project(Path(args.project))
    print(
        f"{identity.distribution} {identity.version}: декларации, ресурсы и"
        f" factory проверены ({identity.source_kind})"
    )
    return 0


def _cmd_test(args: argparse.Namespace) -> int:
    project = Path(args.project)
    tests = project / "tests"
    if not tests.is_dir():
        raise ConfigError(f"tests не найдены: {tests}")
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", str(tests)], cwd=project
    )
    return completed.returncode


def _cmd_build(args: argparse.Namespace) -> int:
    wheel = build_project(Path(args.project), args.poetry)
    print(wheel)
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    target = init_plugin(
        name=args.name,
        package=args.package,
        plugin_id=args.plugin_id,
        title=args.title,
        template=args.template,
        source=args.source,
        output_dir=args.output_dir,
    )
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
