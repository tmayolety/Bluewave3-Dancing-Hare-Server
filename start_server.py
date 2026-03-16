"""
Script principal para iniciar el servidor de datos históricos.
- Con USE_BRIDGE=1: inicia el puente Modbus TCP (única conexión al PLC) + API REST.
  Los paneles Display se conectan por WebSocket al Server; el historiador recibe datos del puente.
- Sin USE_BRIDGE: inicia el monitor de alarmas (conexión directa al PLC por Modbus) + API REST.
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
    uvicorn.run(app, host=API_HOST, port=API_PORT, log_level="info")


async def run_bridge():
    """Inicia el puente Modbus TCP (única conexión al PLC) y WebSocket para paneles."""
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
        raise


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

    if USE_BRIDGE:
        import threading
        api_thread = threading.Thread(target=run_api, daemon=True)
        api_thread.start()
        try:
            await run_bridge()
        except asyncio.CancelledError:
            pass
    else:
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
        pass
    except Exception as e:
        logger.error("Error crítico: %s", e)
