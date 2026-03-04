"""
Sistema de monitoreo de alarmas que se conecta directamente al PLC vía OPC UA
y registra los cambios de estado en la base de datos histórica.
"""
import asyncio
import json
import logging
import os
import time
import struct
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
    ANALOG_POLL_INTERVAL_SEC,
    OPCUA_NAMESPACE,
    OPCUA_GLOBALVARS_BASE_PATH,
    OPCUA_ALARMS_BASE_PATH,
    OPCUA_ALARM_ARRAY_NAME,
    OPCUA_EVENTS_BASE_PATH,
    OPCUA_EVENTS_ARRAY_NAME,
    OPCUA_ANALOG_ARRAY_NAME,
    USE_SIGNAL_ID_AS_INDEX,
    OPCUA_EATON_STATE_SIGNAL,
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Reducir verbosidad de la librería OPC UA
logging.getLogger('opcua').setLevel(logging.WARNING)
logging.getLogger('opcua.client').setLevel(logging.WARNING)

# Configuración OPC UA para alarmas (GlobalVars)
ARR_ALARM_STATE_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{OPCUA_ALARM_ARRAY_NAME}"

# Configuración OPC UA para eventos (GlobalAlarms)
ARR_EVENTS_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_EVENTS_BASE_PATH}.{OPCUA_EVENTS_ARRAY_NAME}"

# Configuración OPC UA para analógicas (GlobalVars)
ARR_ANALOG_VALUES_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{OPCUA_ANALOG_ARRAY_NAME}"

# Archivo de señales (catálogo)
SIGNALS_FILE = os.path.join(os.path.dirname(__file__), "signals.json")

# Archivo de alarmas (catálogo)
ALARMS_FILE = os.path.join(os.path.dirname(__file__), "alarms.json")

# Archivo de eventos (catálogo)
EVENTS_FILE = os.path.join(os.path.dirname(__file__), "events.json")

# Arrays de terceros (alineado con Display y plc_bridge: solo los 5 principales)
THIRD_PARTY_ARRAYS = [
    {"key": "consilium", "file": "consilium.json", "node_name": "arrCONSILIUM", "prefer_position": True},
    {"key": "navigation", "file": "navigation.json", "node_name": "arrNMEA", "prefer_position": True},
    {"key": "asea", "file": "asea.json", "node_name": "arrASEA", "prefer_position": True, "use_sequential_when_no_position": True},
    {"key": "aventics", "file": "aventics.json", "node_name": "arrME", "prefer_position": True, "use_sequential_when_no_position": True},
    {"key": "murphy", "file": "murphy.json", "node_name": "arrGenerators", "prefer_position": True, "use_sequential_when_no_position": True},
]

# Alarma interna para estado de conexión PLC
PLC_CONNECTION_ALARM_ID = "PLC_CONNECTION"
PLC_CONNECTION_ALARM_DESCRIPTION = "PLC Connection Status"

# Estado de PLC Eaton (variable GlobalOPC; nombre configurable por env OPCUA_EATON_STATE_SIGNAL)
EATON_STATE_SIGNAL = OPCUA_EATON_STATE_SIGNAL
EATON_CONNECTED_VALUE = 2
EATON_READ_INTERVAL_CYCLES = 1
EATON_CONNECTION_ALARM_ID = "EATON_PLC_CONNECTION"
EATON_CONNECTION_ALARM_DESCRIPTION = "Eaton PLC Connection Status"


def load_signals_config(path: str) -> dict:
    """Carga la configuración de señales desde un json"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"⚠️ No se pudo cargar {os.path.basename(path)}: {e}")
        return {}

def _coerce_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None

def _coerce_int(value):
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None

def _normalize_signal_type(value: Optional[str]) -> Optional[str]:
    signal_type = str(value or "").lower()
    if signal_type in ("digital", "bool", "boolean"):
        return "digital"
    if signal_type in ("analog", "analogue", "float", "real"):
        return "analog"
    if signal_type in ("word",):
        return "word"
    return None

def _normalize_word_type(value: Optional[str]) -> Optional[str]:
    word_type = str(value or "").lower()
    if word_type in ("bool", "boolean"):
        return "bool"
    if word_type in ("int", "integer"):
        return "int"
    return None

def build_array_index_map(signals_config: dict, number_array: int) -> Dict[int, dict]:
    """
    Construye un mapa indexado por índice (0-based) para señales en arrays de GlobalVars.
    number_array = 1 (digitales), 2 (analógicas)
    """
    index_map: Dict[int, dict] = {}
    for signal_id, cfg in signals_config.items():
        cfg = cfg or {}

        signal_type = _normalize_signal_type(cfg.get("type"))
        if number_array == 1 and signal_type != "digital":
            continue
        if number_array == 2 and signal_type != "analog":
            continue

        if USE_SIGNAL_ID_AS_INDEX:
            try:
                index = int(signal_id) - 1
            except (ValueError, TypeError):
                continue
        else:
            position = cfg.get("position")
            if position is None:
                continue
            try:
                index = int(position) - 1
            except (ValueError, TypeError):
                continue

        if index < 0:
            continue

        index_map[index] = {
            "id": str(signal_id),
            "signal_name": cfg.get("SignalName"),
            "description": cfg.get("description") or cfg.get("SignalName"),
            "group": cfg.get("group"),
            "unit": cfg.get("unit"),
            "direction": cfg.get("direction"),
            "type": cfg.get("type"),
            "number_array": cfg.get("numberArray") or number_array,
            "position": cfg.get("position"),
            "min": _coerce_float(cfg.get("min")),
            "max": _coerce_float(cfg.get("max")),
            "hh": _coerce_float(cfg.get("HH")),
            "h": _coerce_float(cfg.get("H")),
            "l": _coerce_float(cfg.get("L")),
            "ll": _coerce_float(cfg.get("LL")),
        }

    return index_map

def build_mixed_array_index_map(
    signals_config: dict,
    prefer_position: bool = True,
    use_sequential_when_no_position: bool = False
) -> Dict[int, dict]:
    """
    Construye un mapa indexado por índice (0-based) para arrays mixtos (digital + analog).
    """
    sequential_index_map = {}
    if use_sequential_when_no_position:
        try:
            ordered_ids = sorted(
                signals_config.keys(),
                key=lambda value: int(value)
            )
        except Exception:
            ordered_ids = list(signals_config.keys())
        for seq_index, signal_id in enumerate(ordered_ids):
            sequential_index_map[str(signal_id)] = seq_index

    index_map: Dict[int, dict] = {}
    for signal_id, cfg in signals_config.items():
        cfg = cfg or {}
        signal_type = _normalize_signal_type(cfg.get("type"))
        if not signal_type:
            continue
        word_type = _normalize_word_type(cfg.get("wordType"))

        index = None
        position = cfg.get("position")

        if prefer_position and position is not None:
            try:
                index = int(position) - 1
            except (ValueError, TypeError):
                index = None

        if index is None and use_sequential_when_no_position:
            index = sequential_index_map.get(str(signal_id))

        if index is None:
            if USE_SIGNAL_ID_AS_INDEX:
                try:
                    index = int(signal_id) - 1
                except (ValueError, TypeError):
                    continue
            else:
                if position is None:
                    continue
                try:
                    index = int(position) - 1
                except (ValueError, TypeError):
                    continue

        if index < 0:
            continue

        index_map[index] = {
            "id": str(signal_id),
            "signal_name": cfg.get("SignalName"),
            "description": cfg.get("description") or cfg.get("SignalName"),
            "group": cfg.get("group"),
            "unit": cfg.get("unit"),
            "direction": cfg.get("direction"),
            "type": signal_type,
            "word_type": word_type,
            "number_array": cfg.get("numberArray"),
            "position": cfg.get("position"),
            "min": _coerce_float(cfg.get("min")),
            "max": _coerce_float(cfg.get("max")),
            "hh": _coerce_float(cfg.get("HH")),
            "h": _coerce_float(cfg.get("H")),
            "l": _coerce_float(cfg.get("L")),
            "ll": _coerce_float(cfg.get("LL")),
        }
        scale = _coerce_float(cfg.get("scale"))
        if scale is not None:
            index_map[index]["scale"] = scale

    return index_map

def _is_float32_msw_entry(entry: dict) -> bool:
    description = str(entry.get("description") or "").lower()
    return "float32" in description and "msw" in description

def _decode_float32_from_words(msw, lsw):
    try:
        word0 = int(msw) & 0xFFFF
        word1 = int(lsw) & 0xFFFF
    except (ValueError, TypeError):
        return None
    raw = (word0 << 16) | word1
    try:
        return struct.unpack(">f", struct.pack(">I", raw))[0]
    except struct.error:
        return None

def build_events_index_map(events_config: dict) -> Dict[int, dict]:
    """
    Construye un mapa indexado por índice (0-based) para el array arrEvents.
    """
    index_map: Dict[int, dict] = {}
    for event_id, cfg in events_config.items():
        cfg = cfg or {}
        index = None
        position = cfg.get("position")
        if position is not None:
            try:
                index = int(position) - 1
            except (ValueError, TypeError):
                index = None

        if index is None and USE_SIGNAL_ID_AS_INDEX:
            try:
                index = int(event_id) - 1
            except (ValueError, TypeError):
                continue

        if index is None or index < 0:
            continue

        index_map[index] = {
            "id": str(event_id),
            "description": cfg.get("description"),
            "group": cfg.get("group"),
            "signal_id": cfg.get("signalId"),
            "operator": cfg.get("operator"),
            "condition": cfg.get("condition"),
            "delay": cfg.get("delay"),
            "number_array": cfg.get("numberArray"),
            "position": cfg.get("position"),
        }

    return index_map

def _normalize_event_condition(value):
    if value is None:
        return 1
    if isinstance(value, bool):
        return 1 if value else 0
    int_value = _coerce_int(value)
    if int_value is not None:
        return int_value
    float_value = _coerce_float(value)
    if float_value is not None:
        return float_value
    return str(value)

def _normalize_event_operator(value):
    op = str(value or "==").strip()
    return op or "=="

def _is_number(value):
    return isinstance(value, (int, float))

def _event_matches(operator: str, current_value, condition_value) -> bool:
    op = _normalize_event_operator(operator)

    if op in ("==", "="):
        return current_value == condition_value
    if op == "!=":
        return current_value != condition_value

    if _is_number(current_value) and _is_number(condition_value):
        if op == ">":
            return current_value > condition_value
        if op == ">=":
            return current_value >= condition_value
        if op == "<":
            return current_value < condition_value
        if op == "<=":
            return current_value <= condition_value

    return False

def _decode_third_party_entry(entry: dict, array_values: list, index: int):
    if index >= len(array_values):
        return None
    value = array_values[index]
    if value is None:
        return None
    signal_type = entry.get("type")
    if signal_type == "digital":
        try:
            digital_value = 1 if isinstance(value, bool) and value else int(value)
        except (ValueError, TypeError):
            return None
        return digital_value, "digital", 1
    if signal_type == "analog":
        try:
            float_value = float(value)
        except (ValueError, TypeError):
            return None
        scale = entry.get("scale")
        if scale not in (None, 0, 1):
            float_value = float_value / scale
        return float_value, "analog", 1
    if signal_type == "word":
        if _is_float32_msw_entry(entry):
            if index + 1 < len(array_values):
                float_value = _decode_float32_from_words(
                    array_values[index],
                    array_values[index + 1]
                )
                if float_value is not None:
                    scale = entry.get("scale")
                    if scale not in (None, 0, 1):
                        float_value = float_value / scale
                    return float_value, "analog", 2
        word_type = entry.get("word_type")
        if word_type == "bool":
            try:
                int_value = int(value)
            except (ValueError, TypeError):
                return None
            return 1 if int_value != 0 else 0, "digital", 1
        try:
            float_value = float(value)
        except (ValueError, TypeError):
            return None
        scale = entry.get("scale")
        if scale not in (None, 0, 1):
            float_value = float_value / scale
        return float_value, "analog", 1
    return None

class AlarmMonitor:
    def __init__(self, plc_ip: str = None, plc_port: int = None,
                 username: str = None, password: str = None,
                 db_path: str = None, poll_interval: float = None,
                 analog_poll_interval: float = None):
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
        self.last_event_states: Dict[str, int] = {}  # Cache del último evento conocido
        self.last_analog_read_ts: float = 0.0
        self.running = False
        self.client: Optional[Client] = None
        self.connection_status = False
        self.plc_connection_state: Optional[int] = None
        self.last_eaton_state: Optional[int] = None
        self.last_plc_error: Optional[str] = None
        self.initial_alarm_snapshot_done = False
        self.poll_interval = poll_interval or POLL_INTERVAL
        self.analog_poll_interval = analog_poll_interval or ANALOG_POLL_INTERVAL_SEC

        # Cargar señales analógicas desde signals.json
        self.signals_config = load_signals_config(SIGNALS_FILE)
        self.analog_index_map = build_array_index_map(self.signals_config, 2)

        # Cargar alarmas desde alarms.json
        self.alarms_config = load_signals_config(ALARMS_FILE)

        # Cargar eventos desde events.json
        self.events_config = load_signals_config(EVENTS_FILE)
        self.events_index_map = build_events_index_map(self.events_config)

        # Cargar arrays de terceros (mixtos)
        self.third_party_arrays = {}
        for array_cfg in THIRD_PARTY_ARRAYS:
            file_path = os.path.join(os.path.dirname(__file__), array_cfg["file"])
            config = load_signals_config(file_path)
            index_map = build_mixed_array_index_map(
                config,
                prefer_position=bool(array_cfg.get("prefer_position", True)),
                use_sequential_when_no_position=bool(
                    array_cfg.get("use_sequential_when_no_position", False)
                )
            )
            node_name = array_cfg["node_name"]
            node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{node_name}"
            key = array_cfg["key"]
            self.third_party_arrays[key] = {
                "key": key,
                "label": array_cfg.get("label", key),
                "file_path": file_path,
                "config": config,
                "index_map": index_map,
                "node_name": node_name,
                "node_id": node_id,
            }
    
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
            self.last_plc_error = None
            logger.info(f"✅ Conectado al PLC OPC UA: {self.endpoint}")
            self._update_plc_connection_state(True, "connect")
            return True
        
        except Exception as e:
            error_msg = str(e)
            self.last_plc_error = error_msg
            if "TooManySessions" in error_msg:
                logger.error(f"❌ Error: El PLC tiene demasiadas sesiones abiertas")
                logger.error(f"   Espera unos minutos o reinicia el PLC")
            else:
                logger.error(f"❌ Error conectando al PLC: {e}")
            self.connection_status = False
            self.client = None
            self._update_plc_connection_state(False, f"connect_error: {error_msg}")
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
                self._update_plc_connection_state(False, "close")
    
    async def _read_alarm_array(self) -> Dict[str, int]:
        """
        Lee el array completo arrAlarmsStates del PLC (GlobalOPC).
        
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
                    logger.debug(f"⚠️ Error leyendo array arrAlarmsStates: {e}")
                    return None
            
            # Ejecutar en thread pool para no bloquear
            loop = asyncio.get_event_loop()
            array_values = await loop.run_in_executor(None, read_array)
            
            if array_values is None:
                return alarms
            
            # El array contiene números que representan el estado de cada alarma
            # arrAlarmsStates[0] = estado de la alarma con ID "1"
            if isinstance(array_values, (list, tuple)):
                for index, value in enumerate(array_values):
                    alarm_id = str(index + 1)
                    try:
                        alarm_state = int(value) if value is not None else 0
                        alarms[alarm_id] = alarm_state
                    except (ValueError, TypeError):
                        alarms[alarm_id] = 0
            
        except Exception as e:
            logger.error(f"❌ Error leyendo alarmas del PLC: {e}")
        
        return alarms

    async def _read_globalvar_value(self, signal_name: str) -> Optional[int]:
        """Lee una señal suelta desde GlobalOPC."""
        if not signal_name:
            return None
        if not self.connection_status or not self.client:
            return None

        def read_value():
            node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{signal_name}"
            try:
                node = self.client.get_node(node_id)
                return node.get_value()
            except Exception as e:
                logger.debug(f"⚠️ Error leyendo {node_id}: {e}")
                return None

        loop = asyncio.get_event_loop()
        value = await loop.run_in_executor(None, read_value)
        if value is None:
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    def _log_eaton_state(self, value: Optional[int]):
        """Registra cambios de estado del PLC Eaton en logs y en histórico."""
        if value is None:
            return
        if self.last_eaton_state == value:
            return
        previous_state_value = self.last_eaton_state
        self.last_eaton_state = value
        is_connected = value == EATON_CONNECTED_VALUE
        if is_connected:
            logger.info("✅ PLC Eaton conectado (iPlcEatonState=2)")
        else:
            logger.warning(f"⚠️ PLC Eaton desconectado (iPlcEatonState={value})")

        self._ensure_eaton_connection_alarm_catalog()
        self.db.insert_alarm_state_change(
            alarm_id=EATON_CONNECTION_ALARM_ID,
            state=0 if is_connected else 1,
            previous_state=None if previous_state_value is None else (0 if previous_state_value == EATON_CONNECTED_VALUE else 1),
        )

    async def _read_analog_array(self) -> Dict[str, float]:
        """
        Lee el array completo de analógicas (arrRealValues) del PLC.

        Returns:
            Diccionario { "signal_id": value }
        """
        analog_values = {}

        if not self.connection_status or not self.client:
            return analog_values

        try:
            def read_array():
                try:
                    array_node = self.client.get_node(ARR_ANALOG_VALUES_NODE)
                    return array_node.get_value()
                except Exception as e:
                    logger.debug(f"⚠️ Error leyendo array analógico: {e}")
                    return None

            loop = asyncio.get_event_loop()
            array_values = await loop.run_in_executor(None, read_array)

            if array_values is None:
                return analog_values

            if isinstance(array_values, (list, tuple)):
                for index, entry in self.analog_index_map.items():
                    if index >= len(array_values):
                        continue
                    value = array_values[index]
                    if value is None:
                        continue
                    try:
                        analog_values[entry["id"]] = float(value)
                    except (ValueError, TypeError):
                        continue
            else:
                logger.warning(f"⚠️ El array analógico no es lista/tupla: {type(array_values)}")
        except Exception as e:
            logger.error(f"❌ Error leyendo analógicas: {e}")

        return analog_values

    async def _read_events_array(self) -> Dict[str, int]:
        """
        Lee el array completo arrEvents del PLC.

        Returns:
            Diccionario con formato { "event_id": value }
        """
        events = {}

        if not self.connection_status or not self.client:
            return events

        if not self.events_index_map:
            return events

        try:
            def read_array():
                try:
                    array_node = self.client.get_node(ARR_EVENTS_NODE)
                    return array_node.get_value()
                except Exception as e:
                    logger.debug(f"⚠️ Error leyendo array arrEvents: {e}")
                    return None

            loop = asyncio.get_event_loop()
            array_values = await loop.run_in_executor(None, read_array)

            if array_values is None:
                return events

            if isinstance(array_values, (list, tuple)):
                for index, entry in self.events_index_map.items():
                    if index >= len(array_values):
                        continue
                    value = array_values[index]
                    if value is None:
                        continue
                    try:
                        if isinstance(value, bool):
                            events[entry["id"]] = 1 if value else 0
                        elif isinstance(value, (int, float)):
                            events[entry["id"]] = value
                        else:
                            int_value = _coerce_int(value)
                            if int_value is not None:
                                events[entry["id"]] = int_value
                            else:
                                float_value = _coerce_float(value)
                                if float_value is not None:
                                    events[entry["id"]] = float_value
                                else:
                                    continue
                    except (ValueError, TypeError):
                        continue
            else:
                logger.warning(f"⚠️ El array arrEvents no es lista/tupla: {type(array_values)}")
        except Exception as e:
            logger.error(f"❌ Error leyendo eventos del PLC: {e}")

        return events

    async def _read_third_party_arrays(self) -> Dict[str, float]:
        """
        Lee arrays mixtos de terceros y devuelve solo valores numéricos (analog/word).
        """
        third_party_values: Dict[str, float] = {}

        if not self.third_party_arrays:
            return third_party_values
        if not self.connection_status or not self.client:
            return third_party_values

        loop = asyncio.get_event_loop()

        for array_def in self.third_party_arrays.values():
            try:
                node_id = array_def.get("node_id")
                if not node_id:
                    continue

                def read_array():
                    try:
                        array_node = self.client.get_node(node_id)
                        return array_node.get_value()
                    except Exception as e:
                        logger.debug(f"⚠️ Error leyendo array {node_id}: {e}")
                        return None

                array_values = await loop.run_in_executor(None, read_array)
                if array_values is None:
                    continue

                if isinstance(array_values, (list, tuple)):
                    index_map = array_def.get("index_map", {})
                    sorted_indices = sorted(index_map.keys())
                    skip_indices = set()
                    for index in sorted_indices:
                        if index in skip_indices:
                            continue
                        entry = index_map.get(index)
                        if not entry:
                            continue
                        decoded = _decode_third_party_entry(entry, array_values, index)
                        if not decoded:
                            continue
                        value, signal_type, consumed = decoded
                        if consumed == 2:
                            skip_indices.add(index + 1)
                        if signal_type != "analog":
                            continue
                        try:
                            third_party_values[entry["id"]] = float(value)
                        except (ValueError, TypeError):
                            continue
                else:
                    logger.warning(
                        f"⚠️ El array {array_def.get('node_name')} no es lista/tupla: {type(array_values)}"
                    )
            except Exception as e:
                logger.error(f"❌ Error leyendo array tercero {array_def.get('node_name')}: {e}")

        return third_party_values

    def _import_signals_catalog(self):
        """Importa señales analógicas del signals.json al catálogo (si existe)."""
        if not self.analog_index_map and not self.third_party_arrays:
            logger.warning("⚠️ No hay señales analógicas configuradas")
            return

        imported = 0
        for entry in self.analog_index_map.values():
            signal_id = entry["id"]
            success = self.db.insert_signal_catalog(
                signal_id=signal_id,
                signal_name=entry.get("signal_name"),
                description=entry.get("description"),
                group_name=entry.get("group"),
                unit=entry.get("unit"),
                direction=entry.get("direction"),
                signal_type=entry.get("type"),
                number_array=entry.get("number_array"),
                position=entry.get("position"),
                min_value=entry.get("min"),
                max_value=entry.get("max"),
                hh=entry.get("hh"),
                h=entry.get("h"),
                l=entry.get("l"),
                ll=entry.get("ll"),
            )
            if success:
                imported += 1

        for array_def in self.third_party_arrays.values():
            config = array_def.get("config", {})
            index_map = array_def.get("index_map", {})
            for entry in index_map.values():
                if entry.get("type") not in ("analog", "word"):
                    continue
                signal_id = entry["id"]
                cfg = config.get(signal_id, {})
                success = self.db.insert_signal_catalog(
                    signal_id=signal_id,
                    signal_name=entry.get("signal_name"),
                    description=entry.get("description"),
                    group_name=entry.get("group") or cfg.get("group"),
                    unit=entry.get("unit") or cfg.get("unit"),
                    direction=entry.get("direction") or cfg.get("direction"),
                    signal_type=str(entry.get("type") or cfg.get("type") or "").upper(),
                    number_array=entry.get("number_array"),
                    position=entry.get("position"),
                    min_value=entry.get("min"),
                    max_value=entry.get("max"),
                    hh=entry.get("hh"),
                    h=entry.get("h"),
                    l=entry.get("l"),
                    ll=entry.get("ll"),
                )
                if success:
                    imported += 1

        logger.info(f"✅ Catálogo de señales analógicas cargado: {imported} señales")

    def _import_alarms_catalog(self):
        """Importa alarmas del alarms.json al catálogo (si existe)."""
        if not self.alarms_config:
            logger.warning("⚠️ No hay alarmas configuradas")
            return

        imported = 0
        skipped = 0
        for alarm_id, cfg in self.alarms_config.items():
            cfg = cfg or {}
            raw_description = str(cfg.get("description") or "").strip()
            if raw_description.lower() == "spare":
                skipped += 1
                continue
            success = self.db.insert_alarm_catalog(
                alarm_id=str(alarm_id),
                description=raw_description or f"Alarm {alarm_id}",
                group_name=cfg.get("group"),
                type=cfg.get("type"),
                signal_id=cfg.get("signalId"),
                operator=cfg.get("operator"),
                condition_value=cfg.get("condition"),
            )
            if success:
                imported += 1

        logger.info(f"✅ Catálogo de alarmas cargado: {imported} alarmas")
        if skipped > 0:
            logger.info(f"↪ {skipped} alarmas omitidas por description='Spare'")

    def _ensure_plc_connection_alarm_catalog(self):
        """Asegura que la alarma de conexión PLC exista en el catálogo."""
        self.db.insert_alarm_catalog(
            alarm_id=PLC_CONNECTION_ALARM_ID,
            description=PLC_CONNECTION_ALARM_DESCRIPTION,
            group_name="System",
            type="SYSTEM",
            signal_id=None,
            operator=None,
            condition_value=None,
        )

    def _update_plc_connection_state(self, connected: bool, reason: str = ""):
        """Registra cambios de conexión del PLC en logs y en histórico de alarmas."""
        new_state = 0 if connected else 1
        if self.plc_connection_state == new_state:
            return

        previous_state = self.plc_connection_state
        self.plc_connection_state = new_state

        if connected:
            logger.info(f"✅ PLC conectado{f' ({reason})' if reason else ''}")
        else:
            logger.warning(f"⚠️ PLC desconectado{f' ({reason})' if reason else ''}")

        self._ensure_plc_connection_alarm_catalog()
        self.db.insert_alarm_state_change(
            alarm_id=PLC_CONNECTION_ALARM_ID,
            state=new_state,
            previous_state=previous_state,
        )

    def _ensure_eaton_connection_alarm_catalog(self):
        """Asegura que la alarma de conexión PLC Eaton exista en el catálogo."""
        self.db.insert_alarm_catalog(
            alarm_id=EATON_CONNECTION_ALARM_ID,
            description=EATON_CONNECTION_ALARM_DESCRIPTION,
            group_name="System",
            type="SYSTEM",
            signal_id=None,
            operator=None,
            condition_value=None,
        )

    def _import_events_catalog(self):
        """Importa eventos del events.json al catálogo (si existe)."""
        if not self.events_index_map:
            logger.warning("⚠️ No hay eventos configurados")
            return

        imported = 0
        for entry in self.events_index_map.values():
            event_id = entry["id"]
            success = self.db.insert_event_catalog(
                event_id=event_id,
                description=entry.get("description") or f"Event {event_id}",
                group_name=entry.get("group"),
                signal_id=entry.get("signal_id"),
                operator=entry.get("operator"),
                condition_value=entry.get("condition"),
                delay=entry.get("delay"),
                number_array=entry.get("number_array"),
                position=entry.get("position"),
            )
            if success:
                imported += 1

        logger.info(f"✅ Catálogo de eventos cargado: {imported} eventos")
    
    def _is_spare_alarm(self, alarm_id) -> bool:
        """Determina si una alarma debe omitirse por description='Spare'."""
        cfg = self.alarms_config.get(alarm_id)
        if cfg is None:
            cfg = self.alarms_config.get(str(alarm_id))
        if not cfg:
            return False
        description = str(cfg.get("description") or "").strip()
        return description.lower() == "spare"

    def _process_alarm_update_sync(self, alarms: Dict[str, int]) -> tuple:
        """
        Parte bloqueante de process_alarm_update (DB + cache). Se ejecuta en executor
        para no bloquear el event loop y permitir que el WebSocket del bridge
        complete handshakes con los Display.
        Devuelve (changes_count, elapsed).
        """
        if not alarms:
            return (0, 0.0)
        t0 = time.time()
        changes_count = 0
        state_names = {
            0: "NO_ACTIVE",
            1: "ACTIVE",
            2: "ACKNOWLEDGED",
            3: "RESET",
            4: "ACKNOWLEDGED_RESET"
        }

        for alarm_id, new_state in alarms.items():
            try:
                if self._is_spare_alarm(alarm_id):
                    self.last_alarm_states[alarm_id] = new_state
                    continue

                previous_state = self.last_alarm_states.get(alarm_id)
                if previous_state is None:
                    previous_state = self.db.get_alarm_last_state(alarm_id)
                    if previous_state is not None:
                        self.last_alarm_states[alarm_id] = previous_state

                should_insert = False
                if previous_state is None:
                    if (not self.initial_alarm_snapshot_done) and new_state in (1, 3):
                        should_insert = True
                else:
                    if previous_state != new_state and new_state is not None:
                        should_insert = True

                if should_insert:
                    success = self.db.insert_alarm_state_change(
                        alarm_id=alarm_id,
                        state=new_state,
                        previous_state=previous_state
                    )
                    if success:
                        changes_count += 1
                        if changes_count <= 15:
                            prev_name = state_names.get(previous_state, str(previous_state))
                            new_name = state_names.get(new_state, str(new_state))
                            logger.info(f"📝 Alarma {alarm_id}: {prev_name}({previous_state}) → {new_name}({new_state})")

                self.last_alarm_states[alarm_id] = new_state
            except Exception as e:
                logger.error(f"❌ Error procesando alarma {alarm_id}: {e}")

        if alarms and not self.initial_alarm_snapshot_done:
            self.initial_alarm_snapshot_done = True

        return (changes_count, time.time() - t0)

    async def process_alarm_update(self, alarms: Dict[str, int]):
        """
        Procesa una actualización de alarmas desde el PLC. El trabajo pesado (DB + cache)
        se ejecuta en un executor para no bloquear el event loop y evitar que los
        Display no puedan completar el handshake WebSocket con el bridge.
        """
        if not alarms:
            return
        loop = asyncio.get_running_loop()
        changes_count, elapsed = await loop.run_in_executor(
            None, self._process_alarm_update_sync, alarms
        )
        if changes_count > 0:
            logger.info(f"✅ Registrados {changes_count} cambios de estado de alarmas")
        if len(alarms) >= 50 or elapsed >= 0.2:
            logger.info(
                "[PERF] process_alarm_update: %d alarmas, %d cambios, %.3fs (%.0f alarmas/s)",
                len(alarms), changes_count, elapsed, len(alarms) / elapsed if elapsed > 0 else 0
            )

    async def process_event_update(self, events: Dict[str, int]):
        """
        Procesa una actualización de eventos desde el PLC.
        """
        events_count = 0

        for event_id, new_value in events.items():
            try:
                previous_value = self.last_event_states.get(event_id)
                event_cfg = self.events_config.get(event_id, {})
                condition_value = _normalize_event_condition(event_cfg.get("condition"))
                operator_value = event_cfg.get("operator")
                is_active = _event_matches(operator_value, new_value, condition_value)
                was_active = (
                    _event_matches(operator_value, previous_value, condition_value)
                    if previous_value is not None
                    else False
                )

                if previous_value is None:
                    if is_active:
                        if self.db.insert_event_occurrence(event_id):
                            events_count += 1
                            logger.info(f"📌 Evento {event_id} registrado")
                    self.last_event_states[event_id] = new_value
                    continue

                if not was_active and is_active:
                    if self.db.insert_event_occurrence(event_id):
                        events_count += 1
                        logger.info(f"📌 Evento {event_id} registrado")

                self.last_event_states[event_id] = new_value
            except Exception as e:
                logger.error(f"❌ Error procesando evento {event_id}: {e}")

        if events_count > 0:
            logger.info(f"✅ Registrados {events_count} eventos")
    
    async def monitor_loop(self):
        """Loop principal de monitoreo que lee el PLC periódicamente"""
        consecutive_errors = 0
        max_consecutive_errors = 3
        
        cycle_count = 0
        while self.running:
            try:
                cycle_count += 1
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

                # Leer eventos del PLC
                events = await self._read_events_array()
                if events:
                    await self.process_event_update(events)
                else:
                    logger.debug("⚠️ No se pudieron leer eventos del PLC")

                # Leer estado del PLC Eaton (GlobalOPC)
                if cycle_count % EATON_READ_INTERVAL_CYCLES == 0:
                    eaton_state = await self._read_globalvar_value(EATON_STATE_SIGNAL)
                    self._log_eaton_state(eaton_state)

                # Leer analógicas cada intervalo configurado
                now_ts = time.time()
                if (self.analog_index_map or self.third_party_arrays) and (now_ts - self.last_analog_read_ts) >= self.analog_poll_interval:
                    analog_values = await self._read_analog_array()
                    third_party_values = await self._read_third_party_arrays()
                    combined_values: Dict[str, float] = {}
                    if analog_values:
                        combined_values.update(analog_values)
                    if third_party_values:
                        for signal_id, value in third_party_values.items():
                            if signal_id in combined_values:
                                logger.debug(f"⚠️ SignalId duplicado en arrays: {signal_id}")
                            combined_values[signal_id] = value

                    if combined_values:
                        inserted = 0
                        for signal_id, value in combined_values.items():
                            if self.db.insert_analog_history(signal_id, value):
                                inserted += 1
                        logger.info(f"📈 Analógicas guardadas: {inserted} señales")
                    else:
                        logger.debug("⚠️ No se pudieron leer analógicas del PLC")
                    self.last_analog_read_ts = now_ts
                
                consecutive_errors = 0
                
                # Esperar antes de la siguiente lectura
                await asyncio.sleep(self.poll_interval)
            
            except Exception as e:
                consecutive_errors += 1
                self.last_plc_error = str(e)
                logger.error(f"❌ Error en loop de monitoreo: {e}")
                if consecutive_errors >= max_consecutive_errors:
                    self.connection_status = False
                    reason = f"read_errors: {self.last_plc_error}" if self.last_plc_error else "read_errors"
                    self._update_plc_connection_state(False, reason)
                    await asyncio.sleep(RECONNECT_DELAY)
                else:
                    await asyncio.sleep(self.poll_interval)

    def import_catalogs_only(self):
        """
        Solo importa catálogos en la BD (señales, alarmas, eventos).
        Usado cuando el puente (plc_bridge) es el único cliente OPC UA:
        el bridge llamará a process_alarm_update y process_event_update.
        """
        logger.info("📚 Importando catálogos (modo historiador, sin conexión PLC)...")
        self._import_signals_catalog()
        self._import_alarms_catalog()
        self._ensure_plc_connection_alarm_catalog()
        self._import_events_catalog()
        self._ensure_eaton_connection_alarm_catalog()
        logger.info("✅ Catálogos listos para recibir datos del puente")

    async def start(self):
        """Inicia el monitor de alarmas"""
        self.running = True
        logger.info("🚀 Iniciando monitor de alarmas (conexión directa al PLC)...")
        logger.info(f"   PLC: {self.endpoint}")
        logger.info(f"   Base de datos: {self.db.db_path}")
        logger.info(f"   Intervalo de lectura: {self.poll_interval}s")
        logger.info(f"   Intervalo analógicas: {self.analog_poll_interval}s")
        logger.info("")

        # Importar catálogo de señales analógicas (desde signals.json)
        self._import_signals_catalog()

        # Importar catálogo de alarmas (desde alarms.json)
        self._import_alarms_catalog()
        self._ensure_plc_connection_alarm_catalog()

        # Importar catálogo de eventos (desde events.json)
        self._import_events_catalog()
        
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
