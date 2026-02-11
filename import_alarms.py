"""
Script para importar alarmas desde alarms.json a la base de datos.
"""
import json
import logging
from database import Database

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

from config import DATABASE_PATH

def import_alarms_from_json(json_path: str = "alarms.json", db_path: str = None):
    """
    Importa todas las alarmas desde el archivo JSON a la base de datos.
    
    Args:
        json_path: Ruta al archivo alarms.json
        db_path: Ruta a la base de datos (None para usar la configuración por defecto)
    """
    if db_path is None:
        db_path = DATABASE_PATH
    logger.info(f"📖 Leyendo alarmas desde {json_path}...")
    
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            alarms_data = json.load(f)
        
        logger.info(f"✅ Leídas {len(alarms_data)} alarmas desde JSON")
        
        db = Database(db_path)
        
        imported_count = 0
        skipped_count = 0
        error_count = 0
        
        for alarm_id, alarm_info in alarms_data.items():
            try:
                description = str(alarm_info.get("description", "") or "").strip()
                if description.lower() == "spare":
                    skipped_count += 1
                    continue
                success = db.insert_alarm_catalog(
                    alarm_id=alarm_id,
                    description=description,
                    group_name=alarm_info.get("group", None),
                    type=alarm_info.get("type", None),
                    signal_id=alarm_info.get("signalId", None),
                    operator=alarm_info.get("operator", None),
                    condition_value=alarm_info.get("condition", None)
                )
                
                if success:
                    imported_count += 1
                else:
                    error_count += 1
                    logger.warning(f"⚠️ Error importando alarma {alarm_id}")
                
                # Log de progreso cada 100 alarmas
                if (imported_count + error_count) % 100 == 0:
                    logger.info(f"   Progreso: {imported_count + error_count}/{len(alarms_data)} alarmas procesadas...")
            
            except Exception as e:
                error_count += 1
                logger.error(f"❌ Error procesando alarma {alarm_id}: {e}")
        
        logger.info(f"✅ Importación completada:")
        logger.info(f"   ✓ {imported_count} alarmas importadas correctamente")
        if skipped_count > 0:
            logger.info(f"   ↪ {skipped_count} alarmas omitidas por description='Spare'")
        if error_count > 0:
            logger.warning(f"   ⚠ {error_count} alarmas con errores")
        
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
    logger.info("🚀 === IMPORTADOR DE ALARMAS ===")
    logger.info("")
    
    imported, errors = import_alarms_from_json()
    
    if imported > 0:
        logger.info("")
        logger.info("✅ Las alarmas han sido importadas correctamente a la base de datos.")
        logger.info("   Ahora puedes ejecutar el servidor de monitoreo para comenzar a registrar cambios de estado.")
    else:
        logger.error("")
        logger.error("❌ No se pudieron importar las alarmas. Revisa los errores anteriores.")
