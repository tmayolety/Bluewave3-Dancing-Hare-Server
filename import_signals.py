"""
Script para importar señales analógicas desde signals.json a la base de datos.
"""
import json
import logging
from database import Database
from config import DATABASE_PATH

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def import_analog_signals_from_json(json_path: str = "signals.json", db_path: str = None):
    """
    Importa señales analógicas desde signals.json al catálogo.

    Args:
        json_path: Ruta al archivo signals.json
        db_path: Ruta a la base de datos (None para usar la configuración por defecto)
    """
    if db_path is None:
        db_path = DATABASE_PATH

    logger.info(f"📖 Leyendo señales desde {json_path}...")

    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            signals_data = json.load(f)

        logger.info(f"✅ Leídas {len(signals_data)} señales desde JSON")

        db = Database(db_path)
        imported_count = 0
        error_count = 0

        for signal_id, cfg in signals_data.items():
            try:
                if str(cfg.get("type", "")).upper() != "ANALOG":
                    continue
                if int(cfg.get("numberArray", 0)) != 2:
                    continue

                success = db.insert_signal_catalog(
                    signal_id=str(signal_id),
                    signal_name=cfg.get("SignalName"),
                    description=cfg.get("description"),
                    group_name=cfg.get("group"),
                    unit=cfg.get("unit"),
                    direction=cfg.get("direction"),
                    signal_type=cfg.get("type"),
                    number_array=cfg.get("numberArray"),
                    position=cfg.get("position"),
                    min_value=cfg.get("min"),
                    max_value=cfg.get("max"),
                    hh=cfg.get("HH"),
                    h=cfg.get("H"),
                    l=cfg.get("L"),
                    ll=cfg.get("LL"),
                )

                if success:
                    imported_count += 1
                else:
                    error_count += 1

            except Exception as e:
                error_count += 1
                logger.error(f"❌ Error procesando señal {signal_id}: {e}")

        logger.info("✅ Importación de señales analógicas completada:")
        logger.info(f"   ✓ {imported_count} señales analógicas importadas correctamente")
        if error_count > 0:
            logger.warning(f"   ⚠ {error_count} señales con errores")

        return imported_count, error_count

    except FileNotFoundError:
        logger.error(f"❌ Archivo no encontrado: {json_path}")
        return 0, 0
    except json.JSONDecodeError as e:
        logger.error(f"❌ Error decodificando JSON: {e}")
        return 0, 0
    except Exception as e:
        logger.error(f"❌ Error inesperado: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return 0, 0


if __name__ == "__main__":
    logger.info("🚀 === IMPORTADOR DE SEÑALES ANALÓGICAS ===")
    logger.info("")

    imported, errors = import_analog_signals_from_json()

    if imported > 0:
        logger.info("")
        logger.info("✅ Las señales analógicas han sido importadas correctamente.")
    else:
        logger.error("")
        logger.error("❌ No se pudieron importar señales analógicas. Revisa los errores anteriores.")
