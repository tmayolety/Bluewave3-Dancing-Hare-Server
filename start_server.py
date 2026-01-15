"""
Script principal para iniciar el servidor de datos históricos.
Inicia tanto el monitor de alarmas como la API REST.
"""
import asyncio
import logging
import signal
import sys
from alarm_monitor import AlarmMonitor
from api_server import app
import uvicorn
from config import API_HOST, API_PORT

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Variables globales para manejar la señal de cierre
monitor = None
api_server = None

def signal_handler(sig, frame):
    """Maneja señales de interrupción (Ctrl+C)"""
    logger.info("🛑 Recibida señal de interrupción. Cerrando servidores...")
    if monitor:
        monitor.stop()
    if api_server:
        api_server.should_exit = True
    sys.exit(0)

async def run_monitor():
    """Ejecuta el monitor de alarmas"""
    global monitor
    monitor = AlarmMonitor()
    try:
        await monitor.start()
    except Exception as e:
        logger.error(f"❌ Error en monitor: {e}")
        import traceback
        logger.error(traceback.format_exc())

def run_api():
    """Ejecuta el servidor API"""
    global api_server
    logger.info(f"🚀 Iniciando API server en http://{API_HOST}:{API_PORT}")
    uvicorn.run(app, host=API_HOST, port=API_PORT, log_level="info")

async def main():
    """Función principal que inicia ambos servidores"""
    # Registrar manejador de señales
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    logger.info("🚀 === SERVIDOR DE DATOS HISTÓRICOS ===")
    logger.info("")
    logger.info("📊 Iniciando monitor de alarmas y API REST...")
    logger.info("")
    
    # Iniciar monitor en una tarea asíncrona
    monitor_task = asyncio.create_task(run_monitor())
    
    # Iniciar API en un thread separado (uvicorn es síncrono)
    import threading
    api_thread = threading.Thread(target=run_api, daemon=True)
    api_thread.start()
    
    # Esperar a que el monitor termine (o se interrumpa)
    try:
        await monitor_task
    except asyncio.CancelledError:
        logger.info("🛑 Monitor cancelado")
    except Exception as e:
        logger.error(f"❌ Error en monitor: {e}")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 Servidor detenido por el usuario")
    except Exception as e:
        logger.error(f"❌ Error crítico: {e}")
        import traceback
        logger.error(traceback.format_exc())
