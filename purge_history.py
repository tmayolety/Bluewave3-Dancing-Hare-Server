"""
Script para purgar histórico antiguo (alarms_history, events_history, analog_history).
Mantiene solo los últimos N días para evitar que la BD crezca sin límite.

Uso:
  python3 purge_history.py --days 90
  python3 purge_history.py --days 90 --vacuum   # además recupera espacio en disco

Cron (ej. cada domingo a las 3:00):
  0 3 * * 0 cd /opt/alarms-history && python3 purge_history.py --days 90 --vacuum
"""
import argparse
import logging
import os
import sys

# Permitir ejecutar desde /opt/alarms-history o desde el repo
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import DATABASE_PATH
from database import Database

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Purgar histórico antiguo (retención en días)")
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Mantener solo los últimos N días (default: 90)",
    )
    parser.add_argument(
        "--vacuum",
        action="store_true",
        help="Ejecutar VACUUM después para recuperar espacio en disco (puede tardar en BD grandes)",
    )
    parser.add_argument(
        "--db",
        default=None,
        help=f"Ruta a la base de datos (default: DATABASE_PATH o {DATABASE_PATH})",
    )
    args = parser.parse_args()

    db_path = args.db or os.environ.get("DATABASE_PATH", DATABASE_PATH)
    if not os.path.isfile(db_path):
        logger.error("Base de datos no encontrada: %s", db_path)
        sys.exit(1)

    logger.info("Purga de histórico: mantener últimos %d días, DB=%s", args.days, db_path)
    db = Database(db_path)
    result = db.purge_old_history(keep_days=args.days, vacuum=args.vacuum)
    logger.info(
        "Filas borradas: alarms_history=%d, events_history=%d, analog_history=%d",
        result["alarms_history"],
        result["events_history"],
        result["analog_history"],
    )


if __name__ == "__main__":
    main()
