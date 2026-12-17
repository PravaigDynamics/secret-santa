"""Small command line helper.

    python manage.py load people.csv      # add people from a "Name, email" file
    python manage.py status               # player count and how many have drawn
    python manage.py wipe --yes           # delete everything (after the demo)
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app import services
from app.config import get_settings
from app.db import Database
from app.logging_config import configure_logging

logger = logging.getLogger("manage")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Secret Santa admin commands")
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load", help="Add people from a text or CSV file (Name, email per line)")
    load.add_argument("path", type=Path)
    sub.add_parser("status", help="Show draw status")
    wipe = sub.add_parser("wipe", help="Delete all data")
    wipe.add_argument("--yes", action="store_true", help="Confirm deletion")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings.database_url)
    database.create_all()

    with database.session_factory() as db:
        try:
            if args.command == "load":
                result = services.add_participants(db, settings, args.path.read_text(encoding="utf-8"))
                logger.info("Load finished", extra={"added": len(result.added), "skipped": result.skipped})
            elif args.command == "status":
                status = services.draw_status(db)
                logger.info("Status", extra={"players": status.total, "drawn": status.revealed, "locked": status.locked})
            elif args.command == "wipe":
                if not args.yes:
                    logger.error("Refusing to wipe without --yes")
                    return 2
                services.wipe_everything(db)
        except services.ServiceError as exc:
            logger.error("Command failed", extra={"reason": str(exc)})
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
