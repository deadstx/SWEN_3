import argparse
from datetime import datetime
from fnmatch import fnmatchcase
from hashlib import sha256
import logging
import os
from pathlib import Path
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
    if root.tag != "accessLogs" or not source or not len(root):
        raise ValueError("Expected <accessLogs source=...> with at least one entry")

    entries = []
    for element in root:
        if element.tag != "entry" or len(element):
            raise ValueError("Expected a flat <entry> element")

        timestamp = datetime.fromisoformat(element.attrib["timestamp"])
        method = element.attrib["method"].strip()
        path = element.attrib["path"]
        status = int(element.attrib["status"])
        if timestamp.utcoffset() is None or not method or not path.startswith("/") or not 100 <= status <= 599:
            raise ValueError("Invalid timestamp, method, path or status")

        entries.append((source, timestamp, method, path, status))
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
                archived_file = archive_dir / f"{uuid4().hex}-{file.name}"
                file.rename(archived_file)
                if imported:
                    LOGGER.info("Imported %s (%d entries) and archived it", file.name, len(entries))
                else:
                    LOGGER.info("Already imported %s. Archived the duplicate", file.name)
            except (OSError, ValueError, KeyError, ParseError, DefusedXmlException, psycopg.Error):
                LOGGER.exception("Could not complete import for %s", file.name)
                failures += 1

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
