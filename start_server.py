"""
Script principal para iniciar el servidor de datos históricos.
- Con USE_BRIDGE=1: inicia el puente OPC UA (única conexión al PLC) + API REST.
  Los paneles Display se conectan por WebSocket al Server; el historiador recibe datos del puente.
- Sin USE_BRIDGE: inicia el monitor de alarmas (conexión directa al PLC) + API REST (comportamiento anterior).
"""
import asyncio
import logging
import os
import signal
import sys
from alarm_monitor import AlarmMonitor
from api_server import app
import uvicorn
from config import API_HOST, API_PORT

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

USE_BRIDGE = os.getenv("USE_BRIDGE", "0").strip().lower() in ("1", "true", "yes")

monitor = None
bridge = None
api_server = None


def signal_handler(sig, frame):
    """Maneja señales de interrupción (Ctrl+C)"""
    logger.info("🛑 Recibida señal de interrupción. Cerrando servidores...")
    if bridge:
        bridge.stop()
    if monitor:
        monitor.stop()
    if api_server:
        api_server.should_exit = True
    sys.exit(0)


def run_api():
    """Ejecuta el servidor API"""
    global api_server
    logger.info(f"🚀 Iniciando API server en http://{API_HOST}:{API_PORT}")
    uvicorn.run(app, host=API_HOST, port=API_PORT, log_level="info")


async def run_bridge():
    """Inicia el puente OPC UA (única conexión al PLC) y WebSocket para paneles."""
    global monitor, bridge
    from plc_bridge import PLCBridge
    monitor = AlarmMonitor()
    monitor.import_catalogs_only()
    bridge = PLCBridge(historian=monitor)
    try:
        await bridge.start()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"❌ Error en puente: {e}")
        import traceback
        logger.error(traceback.format_exc())


async def run_monitor():
    """Ejecuta el monitor de alarmas (conexión directa al PLC)."""
    global monitor
    monitor = AlarmMonitor()
    try:
        await monitor.start()
    except Exception as e:
        logger.error(f"❌ Error en monitor: {e}")
        import traceback
        logger.error(traceback.format_exc())


async def main():
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    logger.info("🚀 === SERVIDOR DE DATOS HISTÓRICOS ===")
    logger.info("")
    if USE_BRIDGE:
        logger.info("📡 Modo PUENTE: una sola conexión OPC UA al PLC; paneles conectan por WebSocket aquí.")
        logger.info("")
        import threading
        api_thread = threading.Thread(target=run_api, daemon=True)
        api_thread.start()
        try:
            await run_bridge()
        except asyncio.CancelledError:
            logger.info("🛑 Puente cancelado")
    else:
        logger.info("📊 Iniciando monitor de alarmas y API REST...")
        logger.info("")
        import threading
        api_thread = threading.Thread(target=run_api, daemon=True)
        api_thread.start()
        try:
            await run_monitor()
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
