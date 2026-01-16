"""
Sistema de monitoreo de alarmas que se conecta directamente al PLC vía OPC UA
y registra los cambios de estado en la base de datos histórica.
"""
import asyncio
import logging
import time
from typing import Dict, Optional
from opcua import Client, ua
from database import Database
from config import (
    PLC_IP,
    PLC_PORT,
    PLC_USERNAME,
    PLC_PASSWORD,
    RECONNECT_DELAY,
    DATABASE_PATH as DB_PATH,
    POLL_INTERVAL,
    OPCUA_NAMESPACE,
    OPCUA_ALARMS_BASE_PATH,
    OPCUA_ALARM_ARRAY_NAME,
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Reducir verbosidad de la librería OPC UA
logging.getLogger('opcua').setLevel(logging.WARNING)
logging.getLogger('opcua.client').setLevel(logging.WARNING)

# Configuración OPC UA para alarmas (GlobalAlarms)
ARR_ALARM_STATE_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_ALARMS_BASE_PATH}.{OPCUA_ALARM_ARRAY_NAME}"

class AlarmMonitor:
    def __init__(self, plc_ip: str = None, plc_port: int = None, 
                 username: str = None, password: str = None, 
                 db_path: str = None, poll_interval: float = None):
        """
        Inicializa el monitor de alarmas.
        
        Args:
            plc_ip: IP del PLC
            plc_port: Puerto OPC UA del PLC
            username: Usuario OPC UA
            password: Contraseña OPC UA
            db_path: Ruta a la base de datos
            poll_interval: Intervalo de lectura en segundos
        """
        self.plc_ip = plc_ip or PLC_IP
        self.plc_port = plc_port or PLC_PORT
        self.username = username or PLC_USERNAME
        self.password = password or PLC_PASSWORD
        self.endpoint = f"opc.tcp://{self.plc_ip}:{self.plc_port}"
        self.db = Database(db_path or DB_PATH)
        self.last_alarm_states: Dict[str, int] = {}  # Cache del último estado conocido
        self.running = False
        self.client: Optional[Client] = None
        self.connection_status = False
        self.poll_interval = poll_interval or POLL_INTERVAL
    
    def _create_client(self) -> bool:
        """Crea y conecta el cliente OPC UA"""
        try:
            # Cerrar cliente anterior si existe
            if self.client:
                try:
                    self.client.disconnect()
                except:
                    pass
                self.client = None
            
            # Esperar un momento antes de reconectar
            time.sleep(0.5)
            
            self.client = Client(self.endpoint)
            if self.username and self.password:
                self.client.set_user(self.username)
                self.client.set_password(self.password)
            
            self.client.connect()
            self.connection_status = True
            logger.info(f"✅ Conectado al PLC OPC UA: {self.endpoint}")
            return True
        
        except Exception as e:
            error_msg = str(e)
            if "TooManySessions" in error_msg:
                logger.error(f"❌ Error: El PLC tiene demasiadas sesiones abiertas")
                logger.error(f"   Espera unos minutos o reinicia el PLC")
            else:
                logger.error(f"❌ Error conectando al PLC: {e}")
            self.connection_status = False
            self.client = None
            return False
    
    def _close_client(self):
        """Cierra el cliente OPC UA de forma segura"""
        if self.client:
            try:
                self.client.disconnect()
                logger.debug("🔒 Cliente OPC UA desconectado")
            except Exception as e:
                logger.debug(f"⚠️ Error cerrando cliente: {e}")
            finally:
                self.client = None
                self.connection_status = False
    
    async def _read_alarm_array(self) -> Dict[str, int]:
        """
        Lee el array completo arrAlarmState del PLC.
        
        Returns:
            Diccionario con formato { "alarm_id": state }
        """
        alarms = {}
        
        if not self.connection_status or not self.client:
            return alarms
        
        try:
            # Leer el array completo directamente (una sola operación)
            def read_array():
                try:
                    array_node = self.client.get_node(ARR_ALARM_STATE_NODE)
                    array_values = array_node.get_value()
                    return array_values
                except Exception as e:
                    logger.debug(f"⚠️ Error leyendo array arrAlarmState: {e}")
                    return None
            
            # Ejecutar en thread pool para no bloquear
            loop = asyncio.get_event_loop()
            array_values = await loop.run_in_executor(None, read_array)
            
            if array_values is None:
                return alarms
            
            # El array contiene números que representan el estado de cada alarma
            # arrAlarmState[0] = estado de la alarma con ID "0"
            if isinstance(array_values, (list, tuple)):
                for index, value in enumerate(array_values):
                    alarm_id = str(index)
                    try:
                        alarm_state = int(value) if value is not None else 0
                        alarms[alarm_id] = alarm_state
                    except (ValueError, TypeError):
                        alarms[alarm_id] = 0
            
        except Exception as e:
            logger.error(f"❌ Error leyendo alarmas del PLC: {e}")
        
        return alarms
    
    async def process_alarm_update(self, alarms: Dict[str, int]):
        """
        Procesa una actualización de alarmas desde el PLC.
        
        Args:
            alarms: Diccionario con formato { "alarm_id": state }
        """
        changes_count = 0
        
        for alarm_id, new_state in alarms.items():
            try:
                # Obtener el estado anterior desde el cache
                previous_state = self.last_alarm_states.get(alarm_id)
                
                # Si no tenemos estado previo, intentar obtenerlo de la BD
                if previous_state is None:
                    previous_state = self.db.get_alarm_last_state(alarm_id)
                    if previous_state is not None:
                        self.last_alarm_states[alarm_id] = previous_state
                
                # Solo registrar si el estado cambió
                if previous_state != new_state:
                    success = self.db.insert_alarm_state_change(
                        alarm_id=alarm_id,
                        state=new_state,
                        previous_state=previous_state
                    )
                    
                    if success:
                        changes_count += 1
                        state_names = {
                            0: "NO_ACTIVE",
                            1: "ACTIVE",
                            2: "ACKNOWLEDGED",
                            3: "RESET",
                            4: "ACKNOWLEDGED_RESET"
                        }
                        prev_name = state_names.get(previous_state, str(previous_state))
                        new_name = state_names.get(new_state, str(new_state))
                        logger.info(f"📝 Alarma {alarm_id}: {prev_name}({previous_state}) → {new_name}({new_state})")
                    
                    # Actualizar cache
                    self.last_alarm_states[alarm_id] = new_state
                else:
                    # Actualizar cache aunque no haya cambio (para mantener sincronizado)
                    self.last_alarm_states[alarm_id] = new_state
            
            except Exception as e:
                logger.error(f"❌ Error procesando alarma {alarm_id}: {e}")
        
        if changes_count > 0:
            logger.info(f"✅ Registrados {changes_count} cambios de estado de alarmas")
    
    async def monitor_loop(self):
        """Loop principal de monitoreo que lee el PLC periódicamente"""
        consecutive_errors = 0
        max_consecutive_errors = 3
        
        while self.running:
            try:
                # Reconectar si es necesario
                if not self.connection_status:
                    logger.warning("⚠️ Desconectado del PLC, intentando reconectar...")
                    connected = await asyncio.get_event_loop().run_in_executor(
                        None, self._create_client
                    )
                    if not connected:
                        consecutive_errors += 1
                        if consecutive_errors >= max_consecutive_errors:
                            logger.error(f"❌ Demasiados errores consecutivos ({consecutive_errors})")
                            logger.error(f"   Esperando {RECONNECT_DELAY} segundos antes del siguiente intento...")
                            await asyncio.sleep(RECONNECT_DELAY)
                        else:
                            await asyncio.sleep(self.poll_interval)
                        continue
                    else:
                        consecutive_errors = 0
                
                # Leer alarmas del PLC
                alarms = await self._read_alarm_array()
                
                if alarms:
                    await self.process_alarm_update(alarms)
                else:
                    logger.debug("⚠️ No se pudieron leer alarmas del PLC")
                
                consecutive_errors = 0
                
                # Esperar antes de la siguiente lectura
                await asyncio.sleep(self.poll_interval)
            
            except Exception as e:
                consecutive_errors += 1
                logger.error(f"❌ Error en loop de monitoreo: {e}")
                if consecutive_errors >= max_consecutive_errors:
                    self.connection_status = False
                    await asyncio.sleep(RECONNECT_DELAY)
                else:
                    await asyncio.sleep(self.poll_interval)
    
    async def start(self):
        """Inicia el monitor de alarmas"""
        self.running = True
        logger.info("🚀 Iniciando monitor de alarmas (conexión directa al PLC)...")
        logger.info(f"   PLC: {self.endpoint}")
        logger.info(f"   Base de datos: {self.db.db_path}")
        logger.info(f"   Intervalo de lectura: {self.poll_interval}s")
        logger.info("")
        
        # Conectar al PLC
        connected = await asyncio.get_event_loop().run_in_executor(
            None, self._create_client
        )
        
        if not connected:
            logger.warning("⚠️ No se pudo conectar inicialmente. El monitor seguirá intentando...")
        
        # Cargar estados iniciales desde la BD
        logger.info("📖 Cargando estados iniciales desde la base de datos...")
        # Esto se hará automáticamente cuando se detecte el primer cambio
        
        # Iniciar loop de monitoreo
        await self.monitor_loop()
    
    def stop(self):
        """Detiene el monitor de alarmas"""
        self.running = False
        self._close_client()
        logger.info("🛑 Monitor de alarmas detenido")

async def main():
    monitor = AlarmMonitor()
    try:
        await monitor.start()
    except KeyboardInterrupt:
        logger.info("🛑 Monitor detenido por el usuario")
        monitor.stop()
    except Exception as e:
        logger.error(f"❌ Error crítico: {e}")
        import traceback
        logger.error(traceback.format_exc())
        monitor.stop()

if __name__ == "__main__":
    logger.info("🚀 === MONITOR DE ALARMAS (OPC UA Directo) ===")
    logger.info("")
    asyncio.run(main())
