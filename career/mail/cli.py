"""B1 手动拉取与定时轮询入口：python -m career.mail sync|poll。"""
import argparse
import json
import sys

from pydantic import ValidationError

from career.mail.imap_provider import ImapMailProvider
from career.mail.models import MailboxKey, MailFetchStatus, MailSyncResult
from career.mail.polling import run_poll_loop
from career.mail.repository import SqliteMailRepository
from career.mail.settings import MailSettings
from career.mail.sync import MailSyncService


def build_sync_service(
    settings: MailSettings,
) -> tuple[MailSyncService, MailboxKey, SqliteMailRepository]:
    """按本地配置组装真实只读 IMAP、SQLite 仓储与同步服务。"""
    if not settings.is_configured:
        raise ValueError(
            "测试邮箱未配置：请在本机环境变量或未提交的 .env 设置 "
            "MAIL_IMAP_HOST、MAIL_USERNAME、MAIL_PASSWORD。"
        )
    account = settings.account_config
    provider = ImapMailProvider(
        account,
        username=settings.mail_username,
        password=settings.mail_password,
        timeout=settings.mail_timeout_seconds,
    )
    repository = SqliteMailRepository(settings.database_path)
    service = MailSyncService(
        provider,
        repository,
        rescan_max_messages=settings.mail_rescan_max_messages,
    )
    mailbox = MailboxKey(account_id=account.account_id, mailbox=settings.mail_mailbox)
    return service, mailbox, repository


def _print_result(result: MailSyncResult) -> None:
    payload = result.model_dump(mode="json")
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m career.mail",
        description="CareerFlow B1 只读邮箱接入：手动拉取或定时轮询（只读 IMAP）。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("sync", help="立即手动拉取一次")
    poll_parser = subparsers.add_parser("poll", help="立即拉取后按间隔持续轮询")
    poll_parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="轮询间隔秒数；省略时使用 MAIL_POLL_INTERVAL_SECONDS",
    )
    args = parser.parse_args(argv)

    try:
        settings = MailSettings()
    except ValidationError:
        print("本地邮箱配置格式无效，请检查 MAIL_* 环境变量或 .env。", file=sys.stderr)
        return 2
    if not settings.is_configured:
        print(
            "测试邮箱未配置：请在本机环境变量或未提交的 .env 设置 "
            "MAIL_IMAP_HOST、MAIL_USERNAME、MAIL_PASSWORD。",
            file=sys.stderr,
        )
        return 2

    try:
        service, mailbox, repository = build_sync_service(settings)
    except (ValueError, OSError) as exc:
        print(f"无法初始化邮件服务：{type(exc).__name__}", file=sys.stderr)
        return 2

    try:
        if args.command == "sync":
            result = service.sync_once(mailbox)
            _print_result(result)
            return 0 if result.status in (MailFetchStatus.OK, MailFetchStatus.EMPTY) else 1

        interval = (
            settings.mail_poll_interval_seconds if args.interval is None else args.interval
        )
        try:
            run_poll_loop(
                lambda: service.sync_once(mailbox),
                interval,
                on_result=_print_result,
            )
        except ValueError as exc:
            print(f"轮询间隔无效：{exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            return 0
        return 0
    finally:
        repository.close()
