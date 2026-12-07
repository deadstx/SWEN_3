import argparse
from datetime import datetime
from fnmatch import fnmatchcase
from hashlib import sha256
import logging
import os
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
import psycopg
from xml.etree.ElementTree import ParseError


LOGGER = logging.getLogger(__name__)
SCHEMA = Path(__file__).with_name("schema.sql")
MAX_FILE_BYTES = 10 * 1024 * 1024


def parse_entries(content):
    root = fromstring(content, forbid_dtd=True)
    source = root.attrib.get("source", "").strip()
    if root.tag != "accessLogs" or set(root.attrib) != {"source"} or not source or not len(root):
        raise ValueError("Expected <accessLogs source=...> with at least one entry")
    if (root.text or "").strip():
        raise ValueError("Unexpected text in <accessLogs>")

    entries = []
    required_fields = {"timestamp", "method", "path", "status"}
    for index, element in enumerate(root, start=1):
        try:
            if element.tag != "entry" or len(element) or (element.text or "").strip():
                raise ValueError("expected an empty <entry> element")
            if (element.tail or "").strip():
                raise ValueError("unexpected text after </entry>")
            if set(element.attrib) != required_fields:
                raise ValueError("expected exactly the attributes timestamp, method, path and status")

            raw_timestamp = element.attrib["timestamp"]
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", raw_timestamp):
                raise ValueError("timestamp must include seconds and a UTC offset or Z")
            try:
                timestamp = datetime.fromisoformat(raw_timestamp)
            except ValueError as error:
                raise ValueError("timestamp contains an invalid date or time") from error

            method = element.attrib["method"]
            if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", method):
                raise ValueError("method must be a valid HTTP token")

            path = element.attrib["path"]
            if not path.startswith("/") or any(character.isspace() for character in path):
                raise ValueError("path must start with / and contain no whitespace")

            raw_status = element.attrib["status"]
            if not re.fullmatch(r"[1-5][0-9]{2}", raw_status):
                raise ValueError("status must be a three-digit number from 100 to 599")

            entries.append((source, timestamp, method, path, int(raw_status)))
        except ValueError as error:
            raise ValueError(f"Entry {index}: {error}") from error

    return entries


def persist_import(conn, file_name, content_hash, entries):
    with conn.transaction(), conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO access_log_imports (content_hash, file_name)
            VALUES (%s, %s)
            ON CONFLICT (content_hash) DO NOTHING
            RETURNING content_hash
            """,
            (content_hash, file_name),
        )
        if cursor.fetchone() is None:
            return False

        cursor.executemany(
            """
            INSERT INTO access_log_entries
                (content_hash, source_system, occurred_at, http_method, request_path, status_code)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [(content_hash, *entry) for entry in entries],
        )

    return True


def import_files(input_dir, archive_dir, pattern):
    input_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    with psycopg.connect(autocommit=True, connect_timeout=10) as conn:
        with conn.transaction():
            # Serialize schema creation if the scheduled service and --once start together.
            conn.execute("SELECT pg_advisory_xact_lock(604229)")
            conn.execute(SCHEMA.read_text(encoding="utf-8"))

        for file in sorted(input_dir.iterdir()):
            if file.is_symlink() or not file.is_file() or not fnmatchcase(file.name, pattern):
                continue

            try:
                with file.open("rb") as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                if len(content) > MAX_FILE_BYTES:
                    raise ValueError("File exceeds the 10 MiB limit")

                entries = parse_entries(content)
                imported = persist_import(conn, file.name, sha256(content).hexdigest(), entries)
            except (OSError, ValueError, ParseError, DefusedXmlException, psycopg.Error):
                LOGGER.exception("Import failed for %s. File was not archived", file.name)
                failures += 1
                continue

            # persist_import returns only after PostgreSQL commits.
            archived_file = archive_dir / f"{uuid4().hex}-{file.name}"
            try:
                file.rename(archived_file)
            except OSError:
                LOGGER.exception(
                    "Could not archive %s after the database commit. "
                    "The next run can retry without inserting duplicate entries",
                    file.name,
                )
                failures += 1
                continue

            if imported:
                LOGGER.info("Imported %s (%d entries) and archived it", file.name, len(entries))
            else:
                LOGGER.info("Already imported %s. Archived the duplicate", file.name)

    LOGGER.info("Batch finished with %d failed file(s)", failures)
    return failures


def main():
    parser = argparse.ArgumentParser(description="Import XML access logs into PostgreSQL")
    parser.add_argument("--once", action="store_true", help="Run the import immediately and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    input_dir = Path(os.getenv("ACCESS_LOG_INPUT_DIR", "/batch/input")).resolve()
    archive_dir = Path(os.getenv("ACCESS_LOG_ARCHIVE_DIR", "/batch/archive")).resolve()
    pattern = os.getenv("ACCESS_LOG_PATTERN", "access-*.xml")
    if input_dir == archive_dir:
        parser.error("Input and archive directories must differ")

    if args.once:
        raise SystemExit(1 if import_files(input_dir, archive_dir, pattern) else 0)

    timezone = ZoneInfo(os.getenv("ACCESS_LOG_TIMEZONE", "Europe/Vienna"))
    cron = os.getenv("ACCESS_LOG_CRON", "0 1 * * *")
    scheduler = BlockingScheduler(timezone=timezone)
    scheduler.add_job(
        import_files,
        CronTrigger.from_crontab(cron, timezone=timezone),
        args=(input_dir, archive_dir, pattern),
        max_instances=1,
    )
    LOGGER.info("Scheduled access-log import with cron %s (%s), input %s, pattern %s",
                cron, timezone, input_dir, pattern)
    scheduler.start()


if __name__ == "__main__":
    main()
