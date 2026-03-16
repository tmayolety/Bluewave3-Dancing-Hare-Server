"""
Sistema de monitoreo de alarmas que se conecta directamente al PLC vía Modbus TCP
y registra los cambios de estado en la base de datos histórica.
"""
import asyncio
import json
import logging
import os
import time
import struct
from typing import Dict, Optional
from database import Database
from config import (
    PLC_IP,
    PLC_IPS,
    PLC_PRIMARY_IP,
    MODBUS_PLC_PORT,
    MODBUS_ALARM_PORT,
    RECONNECT_DELAY,
    DATABASE_PATH as DB_PATH,
    POLL_INTERVAL,
    ANALOG_POLL_INTERVAL_SEC,
    USE_SIGNAL_ID_AS_INDEX,
    HISTORY_RETENTION_DAYS,
    PURGE_INTERVAL_HOURS,
)
from modbus_client import ModbusClient, build_signal_address_map

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Archivo de señales (catálogo)
SIGNALS_FILE = os.path.join(os.path.dirname(__file__), "signals.json")

# Archivo de alarmas (catálogo)
ALARMS_FILE = os.path.join(os.path.dirname(__file__), "alarms.json")

# Archivo de eventos (catálogo)
EVENTS_FILE = os.path.join(os.path.dirname(__file__), "events.json")

# Arrays de terceros. Solo se usan alarms, signals, events y devices.
THIRD_PARTY_ARRAYS = []

# Alarma interna para estado de conexión PLC
PLC_CONNECTION_ALARM_ID = "PLC_CONNECTION"
PLC_CONNECTION_ALARM_DESCRIPTION = "PLC Connection Status"

# Índice 0 en el array Modbus de alarmas = watchdog interno del PLC (no es alarma catalogada)
PLC_WATCHDOG_ALARM_ID = "0"


def load_signals_config(path: str) -> dict:
    """Carga la configuración de señales desde un json"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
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
        return float_value, "analog", 1
    if signal_type == "word":
        if _is_float32_msw_entry(entry):
            if index + 1 < len(array_values):
                float_value = _decode_float32_from_words(
                    array_values[index],
                    array_values[index + 1]
                )
                if float_value is not None:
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
            plc_port: Puerto Modbus TCP del PLC
            username: (legacy, no usado con Modbus)
            password: (legacy, no usado con Modbus)
            db_path: Ruta a la base de datos
            poll_interval: Intervalo de lectura en segundos
        """
        self.plc_ip = plc_ip or (PLC_IPS[0] if PLC_IPS else PLC_IP)
        self.plc_port = plc_port or MODBUS_PLC_PORT
        self._plc_ips = list(PLC_IPS) if PLC_IPS and not plc_ip else [self.plc_ip]
        self._current_plc_index = 0
        self.db = Database(db_path or DB_PATH)
        self.last_alarm_states: Dict[str, int] = {}
        self.last_event_states: Dict[str, int] = {}
        self.last_analog_read_ts: float = 0.0
        self.running = False
        signal_entries = build_signal_address_map(load_signals_config(SIGNALS_FILE))
        self.modbus = ModbusClient(
            host=self.plc_ip,
            port=self.plc_port,
            alarm_port=MODBUS_ALARM_PORT,
            signal_entries=signal_entries,
        )
        self.connection_status = False
        self.plc_connection_state: Optional[int] = None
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
            key = array_cfg["key"]
            self.third_party_arrays[key] = {
                "key": key,
                "label": array_cfg.get("label", key),
                "file_path": file_path,
                "config": config,
                "index_map": index_map,
            }

    async def _create_client(self) -> bool:
        """Conecta el cliente Modbus TCP. Failover: intenta primario y luego respaldo (PLC_IPS)."""
        try:
            await self.modbus.disconnect()
            await asyncio.sleep(0.5)
            for i in range(len(self._plc_ips)):
                idx = (self._current_plc_index + i) % len(self._plc_ips)
                self.modbus.host = self._plc_ips[idx]
                ok = await self.modbus.connect()
                if ok:
                    self.connection_status = self.modbus.connection_status
                    self.plc_ip = self.modbus.host
                    self._current_plc_index = idx
                    self.last_plc_error = None
                    self._update_plc_connection_state(True, "connect")
                    if i > 0:
                        logger.info("[AlarmMonitor] Failover PLC: conectado a %s", self.modbus.host)
                    return True
            self.last_plc_error = "todas las IPs fallaron"
            self.connection_status = False
            self._update_plc_connection_state(False, "connect_error: all IPs failed")
            return False
        except Exception as e:
            self.last_plc_error = str(e)
            self.connection_status = False
            self._update_plc_connection_state(False, f"connect_error: {e}")
            return False

    def _close_client(self):
        """Cierra el cliente Modbus."""
        self.connection_status = False
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self.modbus.disconnect(), loop=loop)
            else:
                loop.run_until_complete(self.modbus.disconnect())
        except Exception:
            pass
        self._update_plc_connection_state(False, "close")

    async def _read_alarm_array(self) -> Dict[str, int]:
        """Lee alarmas vía Modbus (puerto alarmas)."""
        if not self.connection_status:
            return {}
        self.connection_status = self.modbus.connection_status
        return await self.modbus.read_alarm_array()

    async def _read_globalvar_value(self, signal_name: str) -> Optional[int]:
        """Con Modbus no hay globalvar por nombre."""
        return None

    async def _read_analog_array(self) -> Dict[str, float]:
        """
        Lee el array completo de analógicas (arrRealValues) del PLC.

        Returns:
            Diccionario { "signal_id": value }
        """
        analog_values = {}

        if not self.connection_status or not self.modbus.client:
            return analog_values
        try:
            signals = await self.modbus.read_signals()
            for sid, data in signals.items():
                if data.get("type") == "analog":
                    analog_values[sid] = data.get("value", 0)
        except Exception:
            pass
        return analog_values

    async def _read_events_array(self) -> Dict[str, int]:
        """
        Con Modbus eventos se pueden mapear por dirección si el PLC los expone.
        Returns: Diccionario con formato { "event_id": value }
        """
        if not self.connection_status or not self.events_index_map:
            return {}
        return {}

    async def _read_third_party_arrays(self) -> Dict[str, float]:
        """Con Modbus arrays de terceros se pueden mapear por dirección si el PLC los expone."""
        if not self.third_party_arrays or not self.connection_status:
            return {}
        return {}

    def _import_signals_catalog(self):
        """Importa señales analógicas del signals.json al catálogo (si existe)."""
        if not self.analog_index_map and not self.third_party_arrays:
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


    def _import_alarms_catalog(self):
        """Importa alarmas del alarms.json al catálogo (si existe)."""
        if not self.alarms_config:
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

        self._ensure_plc_connection_alarm_catalog()
        self.db.insert_alarm_state_change(
            alarm_id=PLC_CONNECTION_ALARM_ID,
            state=new_state,
            previous_state=previous_state,
        )

    def _import_events_catalog(self):
        """Importa eventos del events.json al catálogo (si existe)."""
        if not self.events_index_map:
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

    def _is_spare_alarm(self, alarm_id) -> bool:
        """Determina si una alarma debe omitirse por description='Spare'."""
        cfg = self.alarms_config.get(alarm_id)
        if cfg is None:
            cfg = self.alarms_config.get(str(alarm_id))
        if not cfg:
            return False
        description = str(cfg.get("description") or "").strip()
        return description.lower() == "spare"

    def _is_watchdog_alarm(self, alarm_id) -> bool:
        """Alarma 0 = watchdog interno del PLC; no se registra en histórico."""
        return str(alarm_id) == PLC_WATCHDOG_ALARM_ID

    def _process_alarm_update_sync(self, alarms: Dict[str, int]) -> tuple:
        """
        Parte bloqueante de process_alarm_update (DB + cache). Se ejecuta en executor.
        Usa lectura y escritura por lotes en BD para evitar cientos de transacciones por ciclo.
        Devuelve (changes_count, elapsed).
        """
        if not alarms:
            return (0, 0.0)
        t0 = time.time()
        state_names = {
            0: "NO_ACTIVE",
            1: "ACTIVE",
            2: "ACKNOWLEDGED",
            3: "RESET",
            4: "ACKNOWLEDGED_RESET"
        }

        # Alarmas a procesar (excluir Spare y alarma 0 = watchdog interno PLC)
        to_process = {
            aid: state for aid, state in alarms.items()
            if not self._is_spare_alarm(aid) and not self._is_watchdog_alarm(aid)
        }
        for aid, state in alarms.items():
            if self._is_spare_alarm(aid) or self._is_watchdog_alarm(aid):
                self.last_alarm_states[aid] = state

        if not to_process:
            if alarms and not self.initial_alarm_snapshot_done:
                self.initial_alarm_snapshot_done = True
            return (0, time.time() - t0)

        # Una sola consulta para últimos estados que faltan en caché
        ids_missing = [aid for aid in to_process if self.last_alarm_states.get(aid) is None]
        if ids_missing:
            batch = self.db.get_alarm_last_states_batch(ids_missing)
            self.last_alarm_states.update(batch)

        # Decidir qué cambios insertar y recolectarlos
        to_insert = []
        for alarm_id, new_state in to_process.items():
            try:
                previous_state = self.last_alarm_states.get(alarm_id)
                should_insert = False
                if previous_state is None:
                    if (not self.initial_alarm_snapshot_done) and new_state in (1, 3):
                        should_insert = True
                else:
                    if previous_state != new_state and new_state is not None:
                        should_insert = True
                if should_insert:
                    to_insert.append((alarm_id, new_state, previous_state))
                self.last_alarm_states[alarm_id] = new_state
            except Exception:
                pass

        # Una sola transacción para todos los inserts
        if to_insert:
            self.db.insert_alarm_state_changes_batch(to_insert)
        if alarms and not self.initial_alarm_snapshot_done:
            self.initial_alarm_snapshot_done = True

        return (len(to_insert), time.time() - t0)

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
                    self.last_event_states[event_id] = new_value
                    continue

                if not was_active and is_active:
                    if self.db.insert_event_occurrence(event_id):
                        events_count += 1
                self.last_event_states[event_id] = new_value
            except Exception:
                pass

    def _process_analog_update_sync(self, analog_dict: Dict[str, float]) -> None:
        """Escribe en BD el lote de valores analógicos (ejecutar en executor)."""
        if not analog_dict:
            return
        for signal_id, value in analog_dict.items():
            try:
                self.db.insert_analog_history(signal_id, value)
            except Exception:
                pass

    async def process_analog_update(self, analog_dict: Dict[str, float]):
        """
        Procesa una actualización de valores analógicos (desde el bridge).
        Escribe en analog_history para histórico; se ejecuta en executor para no bloquear.
        """
        if not analog_dict:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._process_analog_update_sync, analog_dict)
    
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
                    connected = await self._create_client()
                    if not connected:
                        consecutive_errors += 1
                        if consecutive_errors >= max_consecutive_errors:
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

                # Leer eventos del PLC
                events = await self._read_events_array()
                if events:
                    await self.process_event_update(events)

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
                            combined_values[signal_id] = value

                    if combined_values:
                        for signal_id, value in combined_values.items():
                            self.db.insert_analog_history(signal_id, value)
                    self.last_analog_read_ts = now_ts
                
                consecutive_errors = 0
                
                # Esperar antes de la siguiente lectura
                await asyncio.sleep(self.poll_interval)
            
            except Exception as e:
                consecutive_errors += 1
                self.last_plc_error = str(e)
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
        Usado cuando el puente (plc_bridge) es el único cliente Modbus al PLC:
        el bridge llamará a process_alarm_update y process_event_update.
        """
        self._import_signals_catalog()
        self._import_alarms_catalog()
        self._ensure_plc_connection_alarm_catalog()
        self._import_events_catalog()

    async def _purge_loop(self):
        """Tarea en segundo plano: purga histórico con más de HISTORY_RETENTION_DAYS cada PURGE_INTERVAL_HOURS."""
        loop = asyncio.get_running_loop()
        interval_sec = max(3600, PURGE_INTERVAL_HOURS * 3600)
        # Primera ejecución 5 min después del arranque para no bloquear el inicio
        await asyncio.sleep(300)
        while self.running:
            try:
                await loop.run_in_executor(
                    None,
                    lambda: self.db.purge_old_history(keep_days=HISTORY_RETENTION_DAYS, vacuum=False),
                )
            except Exception as e:
                logger.warning("Purga automática de histórico: %s", e)
            await asyncio.sleep(interval_sec)

    async def start(self):
        """Inicia el monitor de alarmas"""
        self.running = True
        # Importar catálogo de señales analógicas (desde signals.json)
        self._import_signals_catalog()

        # Importar catálogo de alarmas (desde alarms.json)
        self._import_alarms_catalog()
        self._ensure_plc_connection_alarm_catalog()

        # Importar catálogo de eventos (desde events.json)
        self._import_events_catalog()
        
        # Conectar al PLC
        connected = await self._create_client()
        
        # Cargar estados iniciales desde la BD se hará al primer cambio

        # Purga automática de histórico (cada PURGE_INTERVAL_HOURS, retención HISTORY_RETENTION_DAYS)
        purge_task = asyncio.create_task(self._purge_loop())
        
        try:
            # Iniciar loop de monitoreo
            await self.monitor_loop()
        finally:
            purge_task.cancel()
            try:
                await purge_task
            except asyncio.CancelledError:
                pass
    
    def stop(self):
        """Detiene el monitor de alarmas"""
        self.running = False
        self._close_client()

async def main():
    monitor = AlarmMonitor()
    try:
        await monitor.start()
    except KeyboardInterrupt:
        monitor.stop()
    except Exception as e:
        monitor.stop()

if __name__ == "__main__":
    asyncio.run(main())
