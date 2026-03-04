"""
Puente OPC UA: única conexión al PLC, lectura de todo lo que usa Display (server.py)
y servidor WebSocket con el mismo protocolo para que los paneles lean desde aquí.
Así el PLC solo soporta 1 cliente; los Display se conectan al Server.
"""
import asyncio
import json
import logging
import os
import random
import re
import struct
import threading
import time
from typing import Dict, Optional, Any, Callable

from opcua import Client, ua
import websockets

from config import (
    PLC_IP,
    PLC_PORT,
    PLC_USERNAME,
    PLC_PASSWORD,
    OPCUA_NAMESPACE,
    OPCUA_GLOBALVARS_BASE_PATH,
    OPCUA_ALARM_ARRAY_NAME,
    OPCUA_INHIBIT_FBK_ARRAY_NAME,
    OPCUA_INHIBIT_INPUT_ARRAY_NAME,
    OPCUA_ANALOG_ARRAY_NAME,
    USE_SIGNAL_ID_AS_INDEX,
    POLL_INTERVAL,
    RECONNECT_DELAY,
    RECONNECT_INITIAL_DELAY_SEC,
    RECONNECT_MAX_DELAY_SEC,
    OPCUA_CALL_TIMEOUT,
    BRIDGE_WEBSOCKET_PORT,
    BRIDGE_WEBSOCKET_SEND_INTERVAL,
    BRIDGE_OPCUA_MIN_INTERVAL,
    OPCUA_PUMPS_BASE_PATH,
    PUMP_STRUCTURES,
    PUMP_READ_FIELDS,
    BRIDGE_STATION_CONFIG,
)
from config import OPCUA_EVENTS_BASE_PATH, OPCUA_EVENTS_ARRAY_NAME

logging.getLogger("opcua").setLevel(logging.WARNING)
logging.getLogger("opcua.client").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

ENDPOINT = f"opc.tcp://{PLC_IP}:{PLC_PORT}"

# Nodos OPC UA (alineado con Display: array único arrRealValues para digital+analog)
ARR_REAL_VALUES_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.arrRealValues"
ARR_ALARM_STATE_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{OPCUA_ALARM_ARRAY_NAME}"
ARR_ALARM_STRUCT_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrAlarmsInputCfg"
# Inhibit: mismo array que escritura (UI_arrInhibitInput)
ARR_INHIBIT_INPUT_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{OPCUA_INHIBIT_INPUT_ARRAY_NAME}"
ARR_INHIBIT_FBK_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{OPCUA_INHIBIT_FBK_ARRAY_NAME}"
# Array de límites en el PLC (único): lectura y escritura. Estructura [signal_id].rHH, rH, rL, rLL, rMin, rMax
ARR_LIMITS_CFG_NAME = "arrLimitsCfg"
# Cada cuántos ciclos de adquisición se leen los límites del PLC para actualizar signals.json
LIMITS_SYNC_INTERVAL_CYCLES = 50
# Watchdog PLC y paneles: mismo array donde escribimos (UI_arrSysWatchdog). Índice i → signal_id 15001+i.
UI_ARR_SYS_WATCHDOG = "UI_arrSysWatchdog"
ARR_SYS_WATCHDOG_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{UI_ARR_SYS_WATCHDOG}"
SYS_WATCHDOG_SIGNAL_ID_BASE = 15001  # 15001=PLC A, 15002=PLC B, 15003=Historical, 15004-15011=paneles
SYS_WATCHDOG_MAX_ENTRIES = 11
SERVER_WATCHDOG_INDEX = 2  # Índice 0-based en el array Python para read-modify-write del Server (15003)
# El PLC/WAGO OPC UA usa índices 1-based en NodeId para elementos del array: [1]=15001, [2]=15002, [3]=Server, [4]=MSB...
WATCHDOG_NODEID_INDEX_1BASED = True  # Si True, escribimos UI_arrSysWatchdog[wd_idx]; si False, [wd_idx-1]
UI_I_REQ_ACTIVE_STATION = "UI_iReqActiveStation"
I_FBK_ACTIVE_STATION = "iFbkActiveStation"
ACTIVE_STATION_ENGINE_ROOM = 4
ACTIVE_STATION_BRIDGE = 5

DIGITAL_RESYNC_INTERVAL_CYCLES = 25
ALARM_RESYNC_INTERVAL_CYCLES = 25
ALARM_DELAY_POLL_INTERVAL = 15
ALARM_FAST_READ_INTERVAL = 0.1  # Lectura rápida arrAlarmsStates con cliente dedicado (backup si el PLC no notifica datachange)
# Tiempo máximo para enviar CloseSecureChannel al PLC al cerrar (evita canales zombis "no transport connection")
OPCUA_DISCONNECT_GRACE_TIMEOUT_SEC = 2.0
# Cerrar alarm_only_client solo tras N fallos consecutivos o error fatal (evita abrir/cerrar canal en cada glitch)
ALARM_READ_CLOSE_AFTER_CONSECUTIVE_FAILURES = 5
ALARM_PB_PULSE_DURATION_MS = 500
ENGINE_ROOM_ACTIVE_SIGNAL_ID = "engine_room_active"
BRIDGE_ACTIVE_SIGNAL_ID = "bridge_active"
ENGINE_ROOM_ACTIVE_FEEDBACK_SIGNAL_ID = "engine_room_active_feedback"
BRIDGE_ACTIVE_FEEDBACK_SIGNAL_ID = "bridge_active_feedback"

SIGNALS_FILE = os.path.join(os.path.dirname(__file__), "signals.json")
ALARMS_FILE = os.path.join(os.path.dirname(__file__), "alarms.json")
EVENTS_FILE = os.path.join(os.path.dirname(__file__), "events.json")
ARR_EVENTS_NODE = f"ns={OPCUA_NAMESPACE};s={OPCUA_EVENTS_BASE_PATH}.{OPCUA_EVENTS_ARRAY_NAME}"

# Arrays de terceros (mismo conjunto que Display): solo los 5 principales
THIRD_PARTY_ARRAYS = [
    {"key": "consilium", "file": "consilium.json", "node_name": "arrCONSILIUM", "prefer_position": True},
    {"key": "navigation", "file": "navigation.json", "node_name": "arrNMEA", "prefer_position": True},
    {"key": "asea", "file": "asea.json", "node_name": "arrASEA", "prefer_position": True, "use_sequential_when_no_position": True},
    {"key": "aventics", "file": "aventics.json", "node_name": "arrME", "prefer_position": True, "use_sequential_when_no_position": True},
    {"key": "murphy", "file": "murphy.json", "node_name": "arrGenerators", "prefer_position": True, "use_sequential_when_no_position": True},
]
# Señales sueltas en GlobalOPC (igual que Display: solo las que existen en OPC_UA)
EXTRA_GLOBALVAR_SIGNALS = ["xBuzzerActivated", "UI_xActivateHarbourMode"]


def _coerce_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def load_signals_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"⚠️ No se pudo cargar {os.path.basename(path)}: {e}")
        return {}


def load_alarms_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"⚠️ No se pudo cargar {os.path.basename(path)}: {e}")
        return {}


def load_events_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"⚠️ No se pudo cargar {os.path.basename(path)}: {e}")
        return {}


def build_events_index_map(events_config: dict) -> Dict[int, dict]:
    index_map: Dict[int, dict] = {}
    for event_id, cfg in (events_config or {}).items():
        cfg = cfg or {}
        index = None
        pos = cfg.get("position")
        if pos is not None:
            try:
                index = int(pos) - 1
            except (ValueError, TypeError):
                pass
        if index is None and USE_SIGNAL_ID_AS_INDEX:
            try:
                index = int(event_id) - 1
            except (ValueError, TypeError):
                continue
        if index is None or index < 0:
            continue
        index_map[index] = {"id": str(event_id), "description": cfg.get("description")}
    return index_map


def _normalize_signal_type(value: Optional[str]) -> Optional[str]:
    s = str(value or "").lower()
    if s in ("digital", "bool", "boolean"):
        return "digital"
    if s in ("analog", "analogue", "float", "real"):
        return "analog"
    if s == "word":
        return "word"
    return None


def build_array_index_map(signals_config: dict, number_array: int) -> Dict[int, dict]:
    """Mapa índice (0-based) -> {id, description, ...} para digitales (1) o analógicas (2)."""
    index_map: Dict[int, dict] = {}
    for signal_id, cfg in (signals_config or {}).items():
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
            pos = cfg.get("position")
            if pos is None:
                continue
            try:
                index = int(pos) - 1
            except (ValueError, TypeError):
                continue
        if index < 0:
            continue
        desc = cfg.get("description") or cfg.get("SignalName") or f"Signal {signal_id}"
        entry = {"id": str(signal_id), "index": index, "description": desc}
        if number_array == 2:
            entry["structure_name"] = cfg.get("SignalName")
            entry["limits"] = {
                "Min": _coerce_float(cfg.get("min")),
                "Max": _coerce_float(cfg.get("max")),
                "HH": _coerce_float(cfg.get("HH")),
                "H": _coerce_float(cfg.get("H")),
                "L": _coerce_float(cfg.get("L")),
                "LL": _coerce_float(cfg.get("LL")),
            }
        index_map[index] = entry
    return index_map


def build_real_values_index_map(signals_config: dict) -> Dict[int, dict]:
    """
    Mapa índice (0-based) -> entrada para todas las señales en arrRealValues (digital + analog).
    Alineado con Display: un solo array, el tipo viene del JSON.
    """
    index_map: Dict[int, dict] = {}
    for signal_id, cfg in (signals_config or {}).items():
        cfg = cfg or {}
        signal_type_raw = str(cfg.get("type") or "").lower()
        if signal_type_raw in ("digital", "bool", "boolean"):
            entry_type = "digital"
        elif signal_type_raw in ("analog", "analogue", "float", "real"):
            entry_type = "analog"
        else:
            continue
        if USE_SIGNAL_ID_AS_INDEX:
            try:
                index = int(signal_id) - 1
            except (ValueError, TypeError):
                continue
        else:
            pos = cfg.get("position")
            if pos is None:
                continue
            try:
                index = int(pos) - 1
            except (ValueError, TypeError):
                continue
        if index < 0:
            continue
        desc = cfg.get("description") or cfg.get("SignalName") or f"Signal {signal_id}"
        entry = {"id": str(signal_id), "type": entry_type, "index": index, "description": desc}
        if entry_type == "analog":
            entry["structure_name"] = cfg.get("SignalName")
            entry["limits"] = {
                "Min": _coerce_float(cfg.get("min")),
                "Max": _coerce_float(cfg.get("max")),
                "HH": _coerce_float(cfg.get("HH")),
                "H": _coerce_float(cfg.get("H")),
                "L": _coerce_float(cfg.get("L")),
                "LL": _coerce_float(cfg.get("LL")),
            }
        index_map[index] = entry
    return index_map


def _normalize_word_type(value: Optional[str]) -> Optional[str]:
    w = str(value or "").lower()
    if w in ("bool", "boolean"):
        return "bool"
    if w in ("int", "integer"):
        return "int"
    return None


def build_mixed_array_index_map(
    signals_config: dict,
    prefer_position: bool = True,
    use_sequential_when_no_position: bool = False,
) -> Dict[int, dict]:
    """Mapa índice (0-based) -> entrada para arrays mixtos (terceros)."""
    sequential_index_map = {}
    if use_sequential_when_no_position:
        try:
            ordered_ids = sorted(signals_config.keys(), key=lambda v: int(v))
        except Exception:
            ordered_ids = list(signals_config.keys())
        for seq_index, signal_id in enumerate(ordered_ids):
            sequential_index_map[str(signal_id)] = seq_index
    index_map = {}
    for signal_id, cfg in (signals_config or {}).items():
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
                    index = int(signal_id)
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
        description = cfg.get("description") or cfg.get("SignalName") or f"Signal {signal_id}"
        entry = {"id": str(signal_id), "index": index, "description": description, "type": signal_type}
        if signal_type == "word" and word_type:
            entry["word_type"] = word_type
        if signal_type in ("analog", "word"):
            entry["limits"] = {
                "Min": _coerce_float(cfg.get("min")),
                "Max": _coerce_float(cfg.get("max")),
                "HH": _coerce_float(cfg.get("HH")),
                "H": _coerce_float(cfg.get("H")),
                "L": _coerce_float(cfg.get("L")),
                "LL": _coerce_float(cfg.get("LL")),
            }
        scale = _coerce_float(cfg.get("scale"))
        if scale is not None:
            entry["scale"] = scale
        index_map[index] = entry
    return index_map


def _is_float32_msw_entry(entry: dict) -> bool:
    desc = str(entry.get("description") or "").lower()
    return "float32" in desc and "msw" in desc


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


def _decode_third_party_entry(entry: dict, array_values: list, index: int):
    if index >= len(array_values):
        return None
    value = array_values[index]
    if value is None:
        return None
    signal_type = entry.get("type")
    if signal_type == "digital":
        try:
            v = 1 if isinstance(value, bool) and value else int(value)
        except (ValueError, TypeError):
            return None
        return v, "digital", 1
    if signal_type == "analog":
        try:
            fv = float(value)
        except (ValueError, TypeError):
            return None
        scale = entry.get("scale")
        if scale not in (None, 0, 1):
            fv = fv / scale
        return fv, "analog", 1
    if signal_type == "word":
        if _is_float32_msw_entry(entry):
            if index + 1 < len(array_values):
                fv = _decode_float32_from_words(array_values[index], array_values[index + 1])
                if fv is not None:
                    scale = entry.get("scale")
                    if scale not in (None, 0, 1):
                        fv = fv / scale
                    return fv, "analog", 2
        word_type = entry.get("word_type")
        if word_type == "bool":
            try:
                iv = int(value)
            except (ValueError, TypeError):
                return None
            return (1 if iv != 0 else 0), "digital", 1
        try:
            fv = float(value)
        except (ValueError, TypeError):
            return None
        scale = entry.get("scale")
        if scale not in (None, 0, 1):
            fv = fv / scale
        return fv, "analog", 1
    return None


class PLCBridge:
    """
    Un único cliente OPC UA al PLC; mantiene cachés (señales, alarmas, inhibit, delay, etc.)
    y sirve WebSocket con el mismo protocolo que Display para que los paneles lean desde aquí.
    """

    def __init__(self, historian: Optional[Any] = None):
        self.historian = historian  # AlarmMonitor en modo solo-histórico (opcional)
        self.client: Optional[Client] = None
        self.connection_status = False
        self.signals_config = load_signals_config(SIGNALS_FILE)
        self.alarms_config = load_alarms_config(ALARMS_FILE)
        self.events_config = load_events_config(EVENTS_FILE)
        self.digital_index_map = build_array_index_map(self.signals_config, 1)
        self.analog_index_map = build_array_index_map(self.signals_config, 2)
        self.real_values_index_map = build_real_values_index_map(self.signals_config)
        real_max_index = max(self.real_values_index_map.keys(), default=-1)
        self.array_size = real_max_index + 1
        self.events_index_map = build_events_index_map(self.events_config)
        self.third_party_arrays = {}
        for array_cfg in THIRD_PARTY_ARRAYS:
            file_path = os.path.join(os.path.dirname(__file__), array_cfg["file"])
            config = load_signals_config(file_path)
            index_map = build_mixed_array_index_map(
                config,
                prefer_position=bool(array_cfg.get("prefer_position", True)),
                use_sequential_when_no_position=bool(array_cfg.get("use_sequential_when_no_position", False)),
            )
            max_index = max(index_map.keys(), default=-1)
            array_size = max_index + 1 if max_index >= 0 else 0
            node_name = array_cfg["node_name"]
            node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{node_name}"
            key = array_cfg["key"]
            self.third_party_arrays[key] = {
                "key": key,
                "index_map": index_map,
                "node_name": node_name,
                "node_id": node_id,
                "array_size": array_size,
            }

        self.signals_cache: Dict[str, dict] = {}
        self.alarms_cache: Dict[str, int] = {}
        self.alarm_inhibit_cache: Dict[str, Any] = {}
        self.alarm_delay_cache: Dict[str, int] = {}
        self.alarm_invert_cache: Dict[str, int] = {}
        self.alarm_category_cache: Dict[str, int] = {}

        self.cache_lock = asyncio.Lock()
        self.opcua_lock = asyncio.Lock()
        self._last_opcua_ts = 0.0
        self.min_opcua_interval = BRIDGE_OPCUA_MIN_INTERVAL
        self.acquisition_cycle_count = 0
        self._first_cycle_done = False
        self.opcua_type_cache: Dict[str, Any] = {}
        self.signals_file_lock = asyncio.Lock()

        self.active_websockets: set = set()
        self.websocket_lock = asyncio.Lock()
        self.station_by_websocket: Dict[Any, str] = {}
        self.watchdog_toggle: Dict[int, bool] = {}

        self.reconnect_attempts = 0
        self._next_reconnect_at = 0.0
        self.running = False
        self._shutdown = asyncio.Event()
        self.acquisition_task: Optional[asyncio.Task] = None
        self.watchdog_task: Optional[asyncio.Task] = None
        self.alarm_fast_read_task: Optional[asyncio.Task] = None

        # Conexión dedicada para escrituras (ack/reset, comandos): no compite con opcua_lock
        self.command_client: Optional[Client] = None
        # Suscripciones OPC UA (datachange) para latencia mínima como en Display
        self.subscription = None
        self.subscription_handles: Dict[str, Any] = {}
        self.subscription_update_queue: list = []
        self.subscription_queue_lock = threading.Lock()
        self.alarm_subscription_snapshot: Optional[Dict[str, int]] = None
        self.alarm_subscription_lock = threading.Lock()
        self.bootstrap_done = asyncio.Event()
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        self._subscription_queue_max = 2000
        self._pending_drain = False
        self._drain_schedule_lock = threading.Lock()
        self.alarm_only_client: Optional[Client] = None
        self._alarm_read_consecutive_failures = 0

        for alarm_id, cfg in (self.alarms_config or {}).items():
            if not isinstance(cfg, dict):
                continue
            self.alarm_delay_cache[str(alarm_id)] = int(cfg.get("delay", 0) or 0)
            inv = cfg.get("condition", cfg.get("invert", cfg.get("xInvert", 0)))
            self.alarm_invert_cache[str(alarm_id)] = 1 if inv else 0
            t = str(cfg.get("type", "")).strip().lower()
            self.alarm_category_cache[str(alarm_id)] = (
                1 if t == "alarm" else 2 if t == "warning" else 3 if t == "caution" else 0
            )

    def _is_fatal_opcua_error(self, err: Exception) -> bool:
        """Solo conexión perdida o timeout: no reconectar por BadNodeIdUnknown u otros errores de nodo."""
        msg = str(err).lower()
        errno_val = getattr(err, "errno", None)
        if errno_val in (32, 104, 110, 111, 113, 10053, 10054):
            return True
        if getattr(err, "winerror", None) in (10053, 10054):
            return True
        if "connection" in msg and ("reset" in msg or "refused" in msg or "aborted" in msg):
            return True
        if "timeout" in msg:
            return True
        # Errores OPC UA: solo considerar fatales si indican pérdida de conexión/sesión
        mod = getattr(err.__class__, "__module__", "") or ""
        if mod.startswith("opcua."):
            for key in ("connection", "timeout", "session", "disconnect", "closed", "abort"):
                if key in msg:
                    return True
            # BadNodeIdUnknown, Bad, "operation failed", etc.: mantener conexión
            return False
            return False

    def _disconnect_client_gracefully(self, client, timeout_sec: float = None):
        """Intenta desconectar para que el PLC reciba CloseSecureChannel; timeout para no bloquear si el socket ya cayó."""
        if client is None:
            return
        if timeout_sec is None:
            timeout_sec = OPCUA_DISCONNECT_GRACE_TIMEOUT_SEC

        def do_disconnect():
            try:
                client.disconnect()
            except Exception:
                pass

        t = threading.Thread(target=do_disconnect, daemon=True)
        t.start()
        t.join(timeout=timeout_sec)

    def _close_command_client(self):
        if self.command_client:
            c = self.command_client
            self.command_client = None
            self._disconnect_client_gracefully(c)

    def _create_command_client(self) -> bool:
        self._close_command_client()
        try:
            c = Client(ENDPOINT)
            if PLC_USERNAME and PLC_PASSWORD:
                c.set_user(PLC_USERNAME)
                c.set_password(PLC_PASSWORD)
            c.connect()
            self.command_client = c
            return True
        except Exception as e:
            logger.debug(f"⚠️ Conexión dedicada comandos: {e}")
            self.command_client = None
            return False

    async def _ensure_command_client(self) -> bool:
        if self.command_client:
            return True
        if not self.connection_status:
            return False
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._create_command_client)

    def _close_alarm_only_client(self):
        if self.alarm_only_client:
            c = self.alarm_only_client
            self.alarm_only_client = None
            self._disconnect_client_gracefully(c)

    def _create_alarm_only_client(self) -> bool:
        self._close_alarm_only_client()
        try:
            c = Client(ENDPOINT)
            if PLC_USERNAME and PLC_PASSWORD:
                c.set_user(PLC_USERNAME)
                c.set_password(PLC_PASSWORD)
            c.connect()
            self.alarm_only_client = c
            return True
        except Exception:
            self.alarm_only_client = None
            return False

    def _read_alarm_array_sync(self, client: Client) -> Dict[str, int]:
        """Lee arrAlarmsStates con un cliente dado (para alarm_only_client)."""
        out = {}
        try:
            node = client.get_node(ARR_ALARM_STATE_NODE)
            arr = node.get_value()
        except Exception:
            return out
        if not isinstance(arr, (list, tuple)):
            return out
        for i, v in enumerate(arr):
            aid = str(i + 1)
            try:
                out[aid] = int(v) if v is not None else 0
            except (TypeError, ValueError):
                out[aid] = 0
        return out

    def _close_client(self):
        # Borrar suscripción con timeout para que el PLC deje de enviar datachange (evita "no transport connection")
        if self.subscription:
            sub = self.subscription
            self.subscription = None
            self.subscription_handles = {}

            def do_delete():
                try:
                    sub.delete()
                except Exception:
                    pass

            t = threading.Thread(target=do_delete, daemon=True)
            t.start()
            t.join(timeout=OPCUA_DISCONNECT_GRACE_TIMEOUT_SEC)
        self.bootstrap_done.clear()
        self._close_alarm_only_client()
        self._close_command_client()
        if self.client:
            c = self.client
            self.client = None
            self._disconnect_client_gracefully(c)
        self.connection_status = False

    def _create_client(self) -> bool:
        self._close_client()
        time.sleep(0.5)
        try:
            self.client = Client(ENDPOINT)
            if PLC_USERNAME and PLC_PASSWORD:
                self.client.set_user(PLC_USERNAME)
                self.client.set_password(PLC_PASSWORD)
            self.client.connect()
            self.connection_status = True
            self.reconnect_attempts = 0
            logger.info(f"✅ Bridge conectado al PLC: {ENDPOINT}")
            return True
        except Exception as e:
            logger.error(f"❌ Error conectando al PLC: {e}")
            self.connection_status = False
            self.client = None
            return False

    def _compute_reconnect_delay(self) -> float:
        base = RECONNECT_INITIAL_DELAY_SEC * (1.8 ** max(self.reconnect_attempts - 1, 0))
        delay = min(base, RECONNECT_MAX_DELAY_SEC)
        jitter = delay * 0.2
        return delay + random.uniform(-jitter, jitter)

    async def _opcua_call(self, fn, *args, **kwargs):
        async with self.opcua_lock:
            now = time.time()
            wait = self.min_opcua_interval - (now - self._last_opcua_ts)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_opcua_ts = time.time()
            try:
                loop = asyncio.get_event_loop()
                result = await asyncio.wait_for(
                    loop.run_in_executor(None, lambda: fn(*args, **kwargs)),
                    timeout=OPCUA_CALL_TIMEOUT,
                )
                return result
            except asyncio.TimeoutError:
                logger.warning("⚠️ OPC UA timeout, reconectando...")
                self.connection_status = False
                self._close_client()
                raise
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    logger.warning(f"⚠️ Error OPC UA (reconectando): {e!r}")
                    self.connection_status = False
                    self._close_client()
                raise

    async def _read_real_values_array(self) -> Dict[str, dict]:
        """Lee el array único arrRealValues (digital + analog) como en Display."""
        out = {}
        if not self.connection_status or not self.client:
            return out

        def read():
            try:
                node = self.client.get_node(ARR_REAL_VALUES_NODE)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            arr = await self._opcua_call(read)
        except Exception:
            return out
        if not isinstance(arr, (list, tuple)):
            return out
        ts = time.time()
        for index, entry in self.real_values_index_map.items():
            if index >= len(arr):
                continue
            v = arr[index]
            entry_type = entry.get("type", "analog")
            if entry_type == "digital":
                try:
                    val = 1 if (isinstance(v, bool) and v) else int(float(v) if v is not None else 0)
                    if val > 1:
                        val = 1
                except (TypeError, ValueError):
                    continue
                out[entry["id"]] = {
                    "value": val,
                    "type": "digital",
                    "description": entry.get("description", entry["id"]),
                    "timestamp": ts,
                }
            else:
                try:
                    val = float(v)
                except (TypeError, ValueError):
                    continue
                item = {
                    "value": val,
                    "type": "analog",
                    "description": entry.get("description", entry["id"]),
                    "timestamp": ts,
                }
                if entry.get("limits"):
                    item["limits"] = entry["limits"]
                out[entry["id"]] = item
        return out

    async def _read_arr_limits_cfg_async(self) -> Dict[str, dict]:
        """
        Lee límites (rMin, rMax, rHH, rH, rL, rLL) desde arrLimitsCfg[signal_id] en el PLC
        solo para señales analógicas. Retorna {signal_id: {"min": v, "max": v, "HH": v, ...}}.
        """
        out: Dict[str, dict] = {}
        if not self.connection_status or not self.client:
            return out
        analog_ids = [
            entry["id"]
            for entry in self.real_values_index_map.values()
            if entry.get("type") == "analog"
        ]
        if not analog_ids:
            return out
        fields_oplc = ["rMin", "rMax", "rHH", "rH", "rL", "rLL"]
        keys_json = ["min", "max", "HH", "H", "L", "LL"]

        def read_all():
            result = {}
            for signal_id in analog_ids:
                try:
                    idx = int(signal_id)
                except (ValueError, TypeError):
                    continue
                base = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{ARR_LIMITS_CFG_NAME}[{idx}]"
                row = {}
                for opc_f, kj in zip(fields_oplc, keys_json):
                    nid = f"{base}.{opc_f}"
                    try:
                        node = self.client.get_node(nid)
                        val = node.get_value()
                        v = _coerce_float(val)
                        if v is not None:
                            row[kj] = v
                    except Exception as e:
                        logger.debug("limits read %s: %s", nid, e)
                if row:
                    result[signal_id] = row
            return result

        try:
            data = await self._opcua_call(read_all)
            if data:
                return data
        except Exception as e:
            logger.debug("_read_arr_limits_cfg: %s", e)
        return out

    async def _update_signals_json_limits(self, updates_by_id: dict) -> None:
        """Persiste límites en signals.json y actualiza real_values_index_map y signals_config."""
        if not updates_by_id:
            return
        async with self.signals_file_lock:
            current = load_signals_config(SIGNALS_FILE)
            changed = False
            for signal_id, update in updates_by_id.items():
                cfg = current.get(signal_id)
                if not isinstance(cfg, dict):
                    continue
                for key, value in update.items():
                    if value is None:
                        continue
                    if cfg.get(key) != value:
                        cfg[key] = value
                        changed = True
            if not changed:
                return
            try:
                with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
                    json.dump(current, f, indent=2, ensure_ascii=False)
                self.signals_config = current
                for entry in self.real_values_index_map.values():
                    sid = entry.get("id")
                    if sid not in updates_by_id:
                        continue
                    cfg = current.get(sid, {})
                    entry["limits"] = {
                        "Min": _coerce_float(cfg.get("min")),
                        "Max": _coerce_float(cfg.get("max")),
                        "HH": _coerce_float(cfg.get("HH")),
                        "H": _coerce_float(cfg.get("H")),
                        "L": _coerce_float(cfg.get("L")),
                        "LL": _coerce_float(cfg.get("LL")),
                    }
                logger.info("💾 signals.json actualizado con límites desde PLC (%d señales)", len(updates_by_id))
            except Exception as e:
                logger.warning("⚠️ Error guardando signals.json: %s", e)

    async def _read_alarm_array(self) -> Dict[str, int]:
        out = {}
        if not self.connection_status or not self.client:
            return out

        def read():
            try:
                node = self.client.get_node(ARR_ALARM_STATE_NODE)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            arr = await self._opcua_call(read)
        except Exception:
            return out
        if not isinstance(arr, (list, tuple)):
            return out
        for i, v in enumerate(arr):
            aid = str(i + 1)
            try:
                out[aid] = int(v) if v is not None else 0
            except (TypeError, ValueError):
                out[aid] = 0
        return out

    async def _read_inhibit_fbk(self) -> Dict[str, Any]:
        """Lee UI_arrInhibitInput (mismo array donde se escribe inhibit)."""
        out = {}
        if not self.connection_status or not self.client:
            return out

        def read():
            try:
                node = self.client.get_node(ARR_INHIBIT_INPUT_NODE)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            arr = await self._opcua_call(read)
        except Exception:
            return out
        if not isinstance(arr, (list, tuple)):
            return out
        for i, v in enumerate(arr):
            out[str(i + 1)] = bool(int(v)) if v is not None else False
        return out

    def _read_sys_watchdog_array_sync_with_client(self, client: Client) -> Dict[str, int]:
        """Lee UI_arrSysWatchdog (mismo array donde escribimos watchdog de paneles). Retorna {signal_id: 0|1} para 15001..15011."""
        signals: Dict[str, int] = {}
        if not ARR_SYS_WATCHDOG_NODE or not client:
            return signals
        try:
            array_node = client.get_node(ARR_SYS_WATCHDOG_NODE)
            array_values = array_node.get_value()
        except Exception as e:
            if self._is_fatal_opcua_error(e):
                raise
            return signals
        if not isinstance(array_values, (list, tuple)):
            return signals
        for i in range(min(len(array_values), SYS_WATCHDOG_MAX_ENTRIES)):
            signal_id = str(SYS_WATCHDOG_SIGNAL_ID_BASE + i)
            try:
                val = array_values[i]
                signals[signal_id] = 1 if (val and (val is True or (isinstance(val, (int, float)) and int(val)))) else 0
            except (ValueError, TypeError, IndexError):
                signals[signal_id] = 0
        return signals

    def _write_server_watchdog_via_array_sync(self, client: Client, value: bool) -> bool:
        """Escribe solo el bit del Server (índice 2) leyendo el array completo, modificando [2] y reescribiendo el array.
        Muchos PLCs solo aceptan escritura sobre la variable array completa, no en nodos hijo Array[i]."""
        if not ARR_SYS_WATCHDOG_NODE or not client:
            return False
        try:
            array_node = client.get_node(ARR_SYS_WATCHDOG_NODE)
            array_values = array_node.get_value()
            if not isinstance(array_values, (list, tuple)):
                return False
            arr = list(array_values)
            while len(arr) <= SERVER_WATCHDOG_INDEX:
                arr.append(False)
            arr[SERVER_WATCHDOG_INDEX] = bool(value)
            array_node.set_value(ua.Variant(arr, ua.VariantType.Boolean))
            return True
        except Exception as e:
            logger.warning("⚠️ Server watchdog (write array) failed: %s", e)
            return False

    async def _read_sys_watchdog_array_async(self) -> Dict[str, int]:
        """Lee UI_arrSysWatchdog y retorna {15001: 0|1, 15002: ..., ...} para mostrar estado PLC/paneles en Network.vue."""
        signals: Dict[str, int] = {}
        if not ARR_SYS_WATCHDOG_NODE:
            return signals
        if not self.connection_status or not self.client:
            return signals
        try:
            def read_fn():
                return self._read_sys_watchdog_array_sync_with_client(self.client)
            result = await self._opcua_call(read_fn)
            if result:
                return result
        except Exception as e:
            if self._is_fatal_opcua_error(e):
                raise
            logger.debug("⚠️ Error leyendo UI_arrSysWatchdog: %s", e)
        return signals

    def _extract_t_on_delay(self, item):
        if item is None:
            return None
        body = getattr(item, "Body", item)
        if isinstance(body, bytes) and len(body) >= 17:
            return struct.unpack_from("<I", body, 13)[0]
        if isinstance(body, dict):
            return body.get("tOnDelay")
        return getattr(body, "tOnDelay", None)

    def _extract_x_invert(self, item):
        if item is None:
            return None
        body = getattr(item, "Body", item)
        if isinstance(body, dict):
            v = body.get("xInvert", body.get("invert"))
            return 1 if v else 0
        v = getattr(body, "xInvert", None)
        return 1 if (v is True or (isinstance(v, (int, float)) and v != 0)) else 0

    def _extract_e_category(self, item):
        if item is None:
            return None
        body = getattr(item, "Body", item)
        if isinstance(body, dict):
            n = body.get("eCategory", body.get("category"))
        else:
            n = getattr(body, "eCategory", None)
        try:
            n = int(n)
            return n if 0 <= n <= 3 else None
        except (TypeError, ValueError):
            return None

    async def _read_alarm_config_snapshot(self):
        """Lee UI_arrAlarmsInputCfg y actualiza delay, invert, category en cache."""
        if not self.connection_status or not self.client:
            return

        def read():
            try:
                node = self.client.get_node(ARR_ALARM_STRUCT_NODE)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            val = await self._opcua_call(read)
        except Exception:
            return
        if not isinstance(val, (list, tuple)):
            return
        async with self.cache_lock:
            for i, item in enumerate(val):
                aid = str(i + 1)
                d = self._extract_t_on_delay(item)
                if d is not None:
                    self.alarm_delay_cache[aid] = int(d)
                x = self._extract_x_invert(item)
                if x is not None:
                    self.alarm_invert_cache[aid] = x
                c = self._extract_e_category(item)
                if c is not None:
                    self.alarm_category_cache[aid] = c

    async def _read_events_array(self) -> Dict[str, int]:
        out = {}
        if not self.connection_status or not self.client or not self.events_index_map:
            return out

        def read():
            try:
                node = self.client.get_node(ARR_EVENTS_NODE)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            arr = await self._opcua_call(read)
        except Exception:
            return out
        if not isinstance(arr, (list, tuple)):
            return out
        for index, entry in self.events_index_map.items():
            if index >= len(arr):
                continue
            v = arr[index]
            try:
                if isinstance(v, bool):
                    out[entry["id"]] = 1 if v else 0
                else:
                    out[entry["id"]] = int(v) if v is not None else 0
            except (TypeError, ValueError):
                out[entry["id"]] = 0
        return out

    async def _read_active_station(self):
        if not self.connection_status or not self.client:
            return
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{I_FBK_ACTIVE_STATION}"

        def read():
            try:
                node = self.client.get_node(node_id)
                return node.get_value()
            except Exception:
                return None

        try:
            val = await self._opcua_call(read)
        except Exception:
            return
        raw = int(val) if val is not None else 0
        engine_val = 1 if raw == ACTIVE_STATION_ENGINE_ROOM else 0
        bridge_val = 1 if raw == ACTIVE_STATION_BRIDGE else 0
        ts = time.time()
        data = {"type": "digital", "description": "Active station", "timestamp": ts}
        async with self.cache_lock:
            for sig_id, v in (
                (ENGINE_ROOM_ACTIVE_SIGNAL_ID, engine_val),
                (BRIDGE_ACTIVE_SIGNAL_ID, bridge_val),
                (ENGINE_ROOM_ACTIVE_FEEDBACK_SIGNAL_ID, engine_val),
                (BRIDGE_ACTIVE_FEEDBACK_SIGNAL_ID, bridge_val),
            ):
                self.signals_cache[sig_id] = {**data, "value": v, "description": sig_id}
        return

    async def _read_pump_hours(self) -> Dict[str, dict]:
        out = {}
        if not self.connection_status or not self.client:
            return out
        ts = time.time()
        for structure in PUMP_STRUCTURES:
            for field in PUMP_READ_FIELDS:
                node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_PUMPS_BASE_PATH}.{structure}.{field}"

                def read(nid=node_id):
                    try:
                        node = self.client.get_node(nid)
                        return node.get_value()
                    except Exception:
                        return None

                try:
                    val = await self._opcua_call(read)
                except Exception:
                    continue
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    continue
                key = f"{structure}.{field}"
                out[key] = {"value": num, "type": "analog", "description": key, "timestamp": ts}
        return out

    async def _read_third_party_array_async(self, array_key: str) -> Dict[str, dict]:
        """Lee un array de terceros (consilium, navigation, asea, etc.) y devuelve señales para cache."""
        signals = {}
        array_def = self.third_party_arrays.get(array_key)
        if not array_def or not array_def.get("index_map") or not self.connection_status or not self.client:
            return signals
        node_id = array_def["node_id"]
        node_name = array_def["node_name"]
        index_map = array_def["index_map"]
        ts = time.time()

        def read():
            try:
                node = self.client.get_node(node_id)
                return node.get_value()
            except Exception as e:
                if self._is_fatal_opcua_error(e):
                    raise
                return None

        try:
            array_values = await self._opcua_call(read)
        except Exception:
            return signals
        if not isinstance(array_values, (list, tuple)):
            return signals
        skip_indices = set()
        for index in sorted(index_map.keys()):
            if index in skip_indices:
                continue
            entry = index_map.get(index)
            if not entry:
                continue
            decoded = _decode_third_party_entry(entry, array_values, index)
            if decoded is None:
                continue
            decoded_value, decoded_type, consumed = decoded
            if consumed == 2:
                skip_indices.add(index + 1)
            signal_id = entry["id"]
            desc = entry.get("description", f"Signal {signal_id}")
            if decoded_type == "digital":
                signals[signal_id] = {"value": decoded_value, "type": "digital", "description": desc, "timestamp": ts}
            else:
                item = {"value": decoded_value, "type": "analog", "description": desc, "timestamp": ts}
                if entry.get("limits"):
                    item["limits"] = entry["limits"]
                signals[signal_id] = item
        return signals

    async def _read_extra_globalvar_signals_async(self) -> Dict[str, dict]:
        """Lee las señales sueltas de GlobalOPC (xHarbourModeFbk, xPLC_A_ComWatchdog, etc.)."""
        out = {}
        if not self.connection_status or not self.client or not EXTRA_GLOBALVAR_SIGNALS:
            return out
        ts = time.time()
        for signal_name in EXTRA_GLOBALVAR_SIGNALS:
            try:
                val = await self._read_globalvar_value(signal_name)
            except Exception:
                continue
            if val is None:
                continue
            try:
                if isinstance(val, bool):
                    v = 1 if val else 0
                else:
                    v = int(val) if isinstance(val, (int, float)) else 0
            except (TypeError, ValueError):
                v = 0
            out[signal_name] = {"value": v, "type": "digital", "description": signal_name, "timestamp": ts}
        return out

    def _queue_subscription_update(self, signal_id: str, value: Any, signal_type: str, description: str, timestamp: float, raw_value: Any = None):
        """Encola actualización desde callback de subscription (thread-safe)."""
        with self.subscription_queue_lock:
            self.subscription_update_queue.append({
                "signal_id": signal_id, "value": value, "signal_type": signal_type,
                "description": description, "timestamp": timestamp, "raw_value": raw_value,
            })
            if len(self.subscription_update_queue) > self._subscription_queue_max:
                self.subscription_update_queue = self.subscription_update_queue[-self._subscription_queue_max // 2:]

    def datachange_notification(self, node, val, data):
        """Callback OPC UA datachange (se ejecuta en thread del cliente). Actualiza cola o snapshot de alarmas."""
        try:
            node_id_str = str(node.nodeid)
            timestamp = time.time()
            # Array único arrRealValues (digital + analog), igual que Display
            if "arrRealValues" in node_id_str and "[" not in node_id_str and isinstance(val, (list, tuple)):
                for index, value in enumerate(val):
                    entry = self.real_values_index_map.get(index)
                    if not entry or value is None:
                        continue
                    entry_type = entry.get("type", "analog")
                    try:
                        if entry_type == "digital":
                            v = 1 if (isinstance(value, bool) and value) else int(float(value) if value is not None else 0)
                            if v > 1:
                                v = 1
                        else:
                            v = float(value)
                    except (TypeError, ValueError):
                        continue
                    self._queue_subscription_update(
                        entry["id"], v, entry_type,
                        entry.get("description", entry["id"]), timestamp
                    )
            elif OPCUA_ALARM_ARRAY_NAME in node_id_str and "[" not in node_id_str and isinstance(val, (list, tuple)):
                snapshot = {}
                for i, v in enumerate(val):
                    try:
                        snapshot[str(i + 1)] = int(v) if v is not None else 0
                    except (TypeError, ValueError):
                        snapshot[str(i + 1)] = 0
                if snapshot:
                    with self.alarm_subscription_lock:
                        self.alarm_subscription_snapshot = snapshot
                    logger.info(f"[ALARM] datachange: arrAlarmsStates recibido, {len(snapshot)} alarmas, ts={timestamp:.2f}")
            elif OPCUA_INHIBIT_INPUT_ARRAY_NAME in node_id_str and isinstance(val, (list, tuple)):
                for index, value in enumerate(val):
                    aid = str(index + 1)
                    inhib_val = bool(int(value)) if value is not None else False
                    with self.subscription_queue_lock:
                        self.subscription_update_queue.append({
                            "signal_id": f"_inhibit_{aid}", "value": inhib_val,
                            "signal_type": "inhibit", "description": aid, "timestamp": timestamp, "raw_value": None,
                        })
                        if len(self.subscription_update_queue) > self._subscription_queue_max:
                            self.subscription_update_queue = self.subscription_update_queue[-self._subscription_queue_max // 2:]
            elif I_FBK_ACTIVE_STATION in node_id_str:
                try:
                    v = int(val) if val is not None else 0
                    self._queue_subscription_update(I_FBK_ACTIVE_STATION, v, "digital", "iFbkActiveStation", timestamp)
                except (TypeError, ValueError):
                    pass
        except Exception as e:
            logger.debug(f"datachange_notification: {e}")
        self._schedule_drain()

    def _schedule_drain(self):
        """Programa procesamiento inmediato de cola/snapshot en el event loop (desde callback en otro thread)."""
        with self._drain_schedule_lock:
            if self._pending_drain or not self._event_loop or not self.running:
                return
            self._pending_drain = True
        try:
            asyncio.run_coroutine_threadsafe(self._drain_subscription_updates(), self._event_loop)
        except Exception as e:
            logger.debug("[ALARM] _schedule_drain run_coroutine_threadsafe: %s", e)
            with self._drain_schedule_lock:
                self._pending_drain = False

    async def _drain_subscription_updates(self):
        """Procesa cola y snapshot de alarmas de inmediato (sin esperar al ciclo de adquisición)."""
        try:
            await self._process_subscription_queue()
            await self._process_alarm_subscription_snapshot()
        finally:
            with self._drain_schedule_lock:
                self._pending_drain = False

    async def _process_subscription_queue(self):
        """Drena la cola de subscriptions y actualiza signals_cache (y alarm_inhibit si aplica)."""
        with self.subscription_queue_lock:
            updates = list(self.subscription_update_queue)
            self.subscription_update_queue.clear()
        if not updates:
            return
        async with self.cache_lock:
            for u in updates:
                sid = u.get("signal_id")
                if sid is None:
                    continue
                if sid.startswith("_inhibit_"):
                    aid = sid.replace("_inhibit_", "")
                    self.alarm_inhibit_cache[aid] = u.get("value", False)
                    continue
                entry = {"value": u.get("value"), "type": u.get("signal_type", "digital"), "description": u.get("description", sid), "timestamp": u.get("timestamp", time.time())}
                if u.get("raw_value") is not None:
                    entry["raw_value"] = u["raw_value"]
                self.signals_cache[sid] = entry
        self.acquisition_cycle_count = max(self.acquisition_cycle_count, 1)

    async def _process_alarm_subscription_snapshot(self):
        """Drena alarm_subscription_snapshot y actualiza alarms_cache + historiador."""
        with self.alarm_subscription_lock:
            snapshot = self.alarm_subscription_snapshot
            self.alarm_subscription_snapshot = None
        if not snapshot:
            return
        logger.info(f"[ALARM] process_snapshot: drenando subscription, {len(snapshot)} alarmas -> alarms_cache")
        async with self.cache_lock:
            self.alarms_cache = {**self.alarms_cache, **snapshot}
        if self.historian and hasattr(self.historian, "process_alarm_update"):
            await self.historian.process_alarm_update(snapshot)
        self.acquisition_cycle_count = max(self.acquisition_cycle_count, 1)

    async def _setup_subscriptions_async(self):
        """Configura suscripciones OPC UA (datachange) como en Display."""
        if not self.connection_status or not self.client:
            return
        try:
            self.subscription = None
            self.subscription_handles = {}
            period = 100
            logger.info(f"📡 Creando subscription con periodo de {period}ms...")
            self.subscription = await self._opcua_call(self.client.create_subscription, period, self)
            await asyncio.sleep(0.05)
            # Un solo array arrRealValues (digital+analog), arrAlarmsStates, UI_arrInhibitInput (igual que Display)
            nodes_to_sub = [
                ("real_values_array", ARR_REAL_VALUES_NODE, "arrRealValues"),
                ("alarm_array", ARR_ALARM_STATE_NODE, OPCUA_ALARM_ARRAY_NAME),
                ("inhibit_input_array", ARR_INHIBIT_INPUT_NODE, OPCUA_INHIBIT_INPUT_ARRAY_NAME),
            ]
            for key, node_id, name in nodes_to_sub:
                try:
                    node = await self._opcua_call(self.client.get_node, node_id)
                    handle = await self._opcua_call(self.subscription.subscribe_data_change, node)
                    self.subscription_handles[key] = handle
                    logger.info(f"✅ Subscription activa para {name}")
                except Exception as e:
                    logger.warning(f"⚠️ No se pudo suscribir {name}: {e}")
            try:
                fbk_node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{I_FBK_ACTIVE_STATION}"
                node = await self._opcua_call(self.client.get_node, fbk_node_id)
                handle = await self._opcua_call(self.subscription.subscribe_data_change, node)
                self.subscription_handles["active_station_fbk"] = handle
                logger.info("✅ Subscription activa para iFbkActiveStation")
            except Exception as e:
                logger.warning(f"⚠️ No se pudo suscribir iFbkActiveStation: {e}")
            self.bootstrap_done.set()
            logger.info("✅ Bootstrap completado: modo arrays con subscriptions")
            logger.info("[ALARM] post-bootstrap: leyendo arrAlarmsStates inicial...")
            alarms = await self._read_alarm_array()
            if alarms:
                logger.info("[ALARM] post-bootstrap: %d alarmas leídas -> alarms_cache", len(alarms))
                async with self.cache_lock:
                    self.alarms_cache = {**self.alarms_cache, **alarms}
                if self.historian and hasattr(self.historian, "process_alarm_update"):
                    await self.historian.process_alarm_update(alarms)
            inhib = await self._read_inhibit_fbk()
            if inhib:
                self.alarm_inhibit_cache.update(inhib)
        except Exception as e:
            logger.error(f"❌ Error configurando subscriptions: {e}")
            self.subscription = None
            self.bootstrap_done.set()

    async def _acquisition_loop(self):
        cycle = 0
        while self.running:
            try:
                cycle_start_t = time.time()
                cycle += 1
                self.acquisition_cycle_count = cycle

                if not self.connection_status:
                    # Primera conexión sin delay; reconexiones con backoff
                    delay = 0 if self.reconnect_attempts == 0 else self._compute_reconnect_delay()
                    self.reconnect_attempts += 1
                    if delay > 0:
                        logger.warning(f"⚠️ Reconectando al PLC en {delay:.1f}s (intento {self.reconnect_attempts})...")
                        await asyncio.sleep(delay)
                    ok = await asyncio.get_event_loop().run_in_executor(None, self._create_client)
                    if not ok:
                        continue
                    asyncio.create_task(self._setup_subscriptions_async())

                await self._process_subscription_queue()
                await self._process_alarm_subscription_snapshot()

                has_real_values_sub = "real_values_array" in self.subscription_handles
                has_alarm_sub = "alarm_array" in self.subscription_handles

                # Señales principales: un solo array arrRealValues (digital+analog), igual que Display
                signals_from_plc = {}
                if not has_real_values_sub:
                    signals_from_plc = await self._read_real_values_array()
                if signals_from_plc:
                    async with self.cache_lock:
                        for k, v in signals_from_plc.items():
                            self.signals_cache[k] = v

                # Alarmas (polling solo si no hay subscription)
                alarms = {}
                if not has_alarm_sub:
                    alarms = await self._read_alarm_array()
                    if cycle <= 3 or cycle % 20 == 0:
                        logger.info("[ACQ] alarmas por polling (no sub): %d", len(alarms) if alarms else 0)
                if alarms:
                    async with self.cache_lock:
                        self.alarms_cache = {**self.alarms_cache, **alarms}
                    if self.historian and hasattr(self.historian, "process_alarm_update"):
                        await self.historian.process_alarm_update(alarms)

                # Eventos (para historiador)
                events = await self._read_events_array()
                if events and self.historian and hasattr(self.historian, "process_event_update"):
                    await self.historian.process_event_update(events)

                # Inhibit (UI_arrInhibitInput, mismo array que escritura)
                if "inhibit_input_array" not in self.subscription_handles:
                    inhib = await self._read_inhibit_fbk()
                    if inhib:
                        self.alarm_inhibit_cache.update(inhib)

                # Estación activa (cada pocos ciclos)
                if cycle % 5 == 0:
                    await self._read_active_station()

                # Watchdogs PLC/paneles: leer cada ciclo para que el frontend vea el toggle (1↔0)
                # y con watchdogTimeoutSec=6 muestre success mientras cambie, danger si >6s sin cambio
                try:
                    sys_watchdog_signals = await self._read_sys_watchdog_array_async()
                    if sys_watchdog_signals:
                        ts = time.time()
                        async with self.cache_lock:
                            for sid, val in sys_watchdog_signals.items():
                                self.signals_cache[sid] = {
                                    "value": val,
                                    "type": "digital",
                                    "description": f"Watchdog {sid}",
                                    "timestamp": ts,
                                }
                except Exception as e:
                    logger.debug("sys_watchdog: %s", e)

                # Bombas (cada 10 ciclos)
                if cycle % 10 == 0:
                    pump = await self._read_pump_hours()
                    if pump:
                        async with self.cache_lock:
                            for k, v in pump.items():
                                self.signals_cache[k] = v

                # Arrays de terceros (consilium, navigation, asea, etc.) cada 10 ciclos
                if cycle % 10 == 0:
                    for array_def in self.third_party_arrays.values():
                        if not array_def.get("index_map"):
                            continue
                        key = array_def["key"]
                        try:
                            third_signals = await self._read_third_party_array_async(key)
                            if third_signals:
                                async with self.cache_lock:
                                    for sid, data in third_signals.items():
                                        self.signals_cache[sid] = data
                        except Exception as e:
                            logger.debug("third_party %s: %s", key, e)

                # Señales sueltas GlobalOPC (xHarbourModeFbk, xPLC_A_ComWatchdog, etc.) cada 5 ciclos
                if cycle % 5 == 0 and EXTRA_GLOBALVAR_SIGNALS:
                    try:
                        extra_signals = await self._read_extra_globalvar_signals_async()
                        if extra_signals:
                            async with self.cache_lock:
                                for sid, data in extra_signals.items():
                                    self.signals_cache[sid] = data
                    except Exception as e:
                        logger.debug("extra_globalvar: %s", e)

                # Alarm config (delay/invert/category) cada N ciclos (pesado)
                if cycle % max(1, int(ALARM_DELAY_POLL_INTERVAL / POLL_INTERVAL)) == 0:
                    await self._read_alarm_config_snapshot()

                # Límites desde arrLimitsCfg: cada LIMITS_SYNC_INTERVAL_CYCLES para no sobrecargar el PLC
                if cycle % LIMITS_SYNC_INTERVAL_CYCLES == 0:
                    try:
                        limits_from_plc = await self._read_arr_limits_cfg_async()
                        if limits_from_plc:
                            await self._update_signals_json_limits(limits_from_plc)
                    except Exception as e:
                        logger.debug("sync limits from PLC: %s", e)

                if not self._first_cycle_done and (signals_from_plc or alarms):
                    n_sig = len(signals_from_plc) if signals_from_plc else 0
                    n_al = len(alarms) if alarms else 0
                    logger.info(f"✅ Bridge: primer ciclo completado (señales={n_sig}, alarmas={n_al})")
                    self._first_cycle_done = True

                cycle_elapsed = time.time() - cycle_start_t
                if cycle == 1 or cycle % 10 == 0 or cycle_elapsed > 1.0:
                    logger.info("[ACQ] ciclo %d: %.3fs (has_alarm_sub=%s, alarms_poll=%d)", cycle, cycle_elapsed, "alarm_array" in self.subscription_handles, len(alarms) if alarms else 0)
                await asyncio.sleep(POLL_INTERVAL)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"❌ Error en acquisition_loop: {e}")
                await asyncio.sleep(POLL_INTERVAL)

    def _write_watchdogs_sync(self, client: Client, updates: list) -> None:
        """Escribe todos los watchdogs en una sola pasada (conexión dedicada)."""
        for node_id, val in updates:
            try:
                node = client.get_node(node_id)
                node.set_value(ua.Variant(val, ua.VariantType.Boolean))
            except Exception as e:
                logger.warning("⚠️ Watchdog write failed for %s: %s", node_id, e)

    async def _alarm_fast_read_loop(self):
        """Lectura rápida de arrAlarmsStates cada ALARM_FAST_READ_INTERVAL con cliente dedicado (backup si el PLC no notifica datachange)."""
        logger.info("[ALARM] fast_read_loop: esperando bootstrap_done...")
        await self.bootstrap_done.wait()
        logger.info("[ALARM] fast_read_loop: bootstrap listo, iniciando lectura cada %.2fs", ALARM_FAST_READ_INTERVAL)
        loop = asyncio.get_event_loop()
        fast_read_count = 0
        while self.running:
            try:
                await asyncio.sleep(ALARM_FAST_READ_INTERVAL)
                if not self.connection_status:
                    continue
                if not self.alarm_only_client:
                    ok = await loop.run_in_executor(None, self._create_alarm_only_client)
                    if not ok:
                        logger.warning("[ALARM] fast_read_loop: no se pudo crear alarm_only_client")
                        continue
                try:
                    alarm_data = await loop.run_in_executor(
                        None, lambda: self._read_alarm_array_sync(self.alarm_only_client)
                    )
                except Exception as e:
                    self._alarm_read_consecutive_failures += 1
                    must_close = (
                        self._is_fatal_opcua_error(e)
                        or self._alarm_read_consecutive_failures >= ALARM_READ_CLOSE_AFTER_CONSECUTIVE_FAILURES
                    )
                    if must_close:
                        logger.warning(
                            "[ALARM] fast_read_loop: lectura falló (fatal=%s, fallos=%d), cerrando canal: %s",
                            self._is_fatal_opcua_error(e),
                            self._alarm_read_consecutive_failures,
                            e,
                        )
                        self._close_alarm_only_client()
                        self._alarm_read_consecutive_failures = 0
                    else:
                        logger.debug("[ALARM] fast_read_loop: lectura falló (intento %d): %s", self._alarm_read_consecutive_failures, e)
                    continue
                self._alarm_read_consecutive_failures = 0
                if not alarm_data:
                    continue
                fast_read_count += 1
                if fast_read_count == 1 or fast_read_count % 50 == 0:
                    logger.info("[ALARM] fast_read_loop: ok, %d alarmas (iteración %d)", len(alarm_data), fast_read_count)
                async with self.cache_lock:
                    self.alarms_cache = {**self.alarms_cache, **alarm_data}
                if self.historian and hasattr(self.historian, "process_alarm_update"):
                    await self.historian.process_alarm_update(alarm_data)
                self.acquisition_cycle_count = max(self.acquisition_cycle_count, 1)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[ALARM] fast_read_loop excepción: %s", e)
                await asyncio.sleep(1.0)

    async def _watchdog_loop(self):
        """Escribe UI_arrSysWatchdog[index] para cada estación conectada (toggle cada 1s) y el propio Server en índice 2.
        El watchdog del Server se escribe leyendo el array completo, poniendo [2]=toggle y reescribiendo el array
        (muchos PLCs solo aceptan escritura en la variable array completa). Paneles siguen por command_client."""
        while self.running:
            await asyncio.sleep(1)
            if not self.connection_status:
                continue
            updates = []
            # Toggle del Server (índice 2 → 15003) cada segundo
            self.watchdog_toggle[SERVER_WATCHDOG_INDEX] = not self.watchdog_toggle.get(SERVER_WATCHDOG_INDEX, False)
            server_val = self.watchdog_toggle[SERVER_WATCHDOG_INDEX]
            node_id_server = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{UI_ARR_SYS_WATCHDOG}[{SERVER_WATCHDOG_INDEX}]"
            updates.append((node_id_server, server_val))
            if not getattr(self, "_server_watchdog_logged", False):
                logger.info("💓 Server watchdog: read-modify-write array UI_arrSysWatchdog[2] (15003) cada 1s")
                self._server_watchdog_logged = True
            async with self.websocket_lock:
                stations = set(self.station_by_websocket.values())
            # Log periódico (cada ~30 s): solo se escribe watchdog para IPs que están en BRIDGE_STATIONS
            if not getattr(self, "_watchdog_panels_log_count", None):
                self._watchdog_panels_log_count = 0
            self._watchdog_panels_log_count += 1
            if self._watchdog_panels_log_count % 30 == 1 and stations:
                writing = [s for s in sorted(stations) if BRIDGE_STATION_CONFIG.get(s) and BRIDGE_STATION_CONFIG.get(s).get("watchdog_index") is not None]
                unknown = sorted(stations - set(writing))
                names = [BRIDGE_STATION_CONFIG.get(s, {}).get("name", s) for s in writing]
                logger.info("💓 Watchdog paneles: escribiendo para %s → %s", writing, names)
                if unknown:
                    logger.info("   (conectados pero no en BRIDGE_STATIONS, sin watchdog: %s)", unknown)
            for station_id in stations:
                cfg = BRIDGE_STATION_CONFIG.get(station_id)
                if not cfg:
                    continue
                wd_idx = cfg.get("watchdog_index")
                if wd_idx is None:
                    continue
                # PLC/WAGO usa índice 1-based en NodeId del array: [4]=MSB, [7]=ER Lobby, [8]=Crew Mess
                array_idx = wd_idx if WATCHDOG_NODEID_INDEX_1BASED else (wd_idx - 1)
                self.watchdog_toggle[wd_idx] = not self.watchdog_toggle.get(wd_idx, False)
                node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{UI_ARR_SYS_WATCHDOG}[{array_idx}]"
                updates.append((node_id, self.watchdog_toggle[wd_idx]))
            # Server: leer array, poner [2]=server_val, escribir array completo (PLC suele requerir escritura en variable completa)
            if self.client:
                try:
                    await self._opcua_call(
                        lambda: self._write_server_watchdog_via_array_sync(self.client, server_val)
                    )
                except Exception as e:
                    logger.warning("⚠️ Server watchdog (array) _opcua_call failed: %s", e)
            # Panel watchdogs: command_client o fallback self.client
            panel_updates = [u for u in updates if u[0] != node_id_server]
            if not panel_updates:
                continue
            ok = await self._ensure_command_client()
            if ok and self.command_client:
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, lambda: self._write_watchdogs_sync(self.command_client, panel_updates))
            elif self.client:
                for node_id, val in panel_updates:
                    def write(nid=node_id, v=val):
                        try:
                            node = self.client.get_node(nid)
                            node.set_value(ua.Variant(v, ua.VariantType.Boolean))
                            return True
                        except Exception as e:
                            logger.warning("⚠️ Watchdog write failed (fallback) for %s: %s", nid, e)
                            return False
                    try:
                        await self._opcua_call(write)
                    except Exception as e:
                        logger.warning("⚠️ Watchdog _opcua_call failed for %s: %s", node_id, e)

    def _write_globalvar_sync(self, client: Client, signal_name: str, value: Any) -> bool:
        """Escritura síncrona en un cliente (para command_client dedicado)."""
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{signal_name}"
        try:
            node = client.get_node(node_id)
            vt = self.opcua_type_cache.get(node_id)
            if vt is None:
                vt = node.get_data_type_as_variant_type()
                self.opcua_type_cache[node_id] = vt
            if vt == ua.VariantType.Boolean:
                cast = bool(value) if not isinstance(value, bool) else value
            elif vt in (
                ua.VariantType.SByte, ua.VariantType.Byte,
                ua.VariantType.Int16, ua.VariantType.UInt16,
                ua.VariantType.Int32, ua.VariantType.UInt32,
                ua.VariantType.Int64, ua.VariantType.UInt64,
            ):
                cast = int(value)
            elif vt in (ua.VariantType.Float, ua.VariantType.Double):
                cast = float(value)
            else:
                cast = value
            node.set_value(ua.Variant(cast, vt))
            return True
        except Exception as e:
            logger.error(f"❌ Error escribiendo {signal_name}: {e}")
            return False

    async def _write_globalvar(self, signal_name: str, value: Any) -> bool:
        if not self.connection_status:
            return False
        ok = await self._ensure_command_client()
        if ok and self.command_client:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None, lambda: self._write_globalvar_sync(self.command_client, signal_name, value)
            )
        if not self.client:
            return False
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{signal_name}"

        def write():
            try:
                node = self.client.get_node(node_id)
                vt = self.opcua_type_cache.get(node_id)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[node_id] = vt
                if vt == ua.VariantType.Boolean:
                    cast = bool(value) if not isinstance(value, bool) else value
                elif vt in (
                    ua.VariantType.SByte, ua.VariantType.Byte,
                    ua.VariantType.Int16, ua.VariantType.UInt16,
                    ua.VariantType.Int32, ua.VariantType.UInt32,
                    ua.VariantType.Int64, ua.VariantType.UInt64,
                ):
                    cast = int(value)
                elif vt in (ua.VariantType.Float, ua.VariantType.Double):
                    cast = float(value)
                else:
                    cast = value
                node.set_value(ua.Variant(cast, vt))
                return True
            except Exception as e:
                logger.error(f"❌ Error escribiendo {signal_name}: {e}")
                return False

        try:
            return await self._opcua_call(write)
        except Exception:
            return False

    async def _write_opcua_value(self, structure_name: str, field_name: str, value: Any) -> bool:
        if not self.connection_status or not self.client:
            return False
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_PUMPS_BASE_PATH}.{structure_name}.{field_name}"

        def write():
            try:
                node = self.client.get_node(node_id)
                vt = self.opcua_type_cache.get(node_id)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[node_id] = vt
                cast = bool(value) if vt == ua.VariantType.Boolean else (int(value) if vt in (
                    ua.VariantType.SByte, ua.VariantType.Byte, ua.VariantType.Int16, ua.VariantType.UInt16,
                    ua.VariantType.Int32, ua.VariantType.UInt32, ua.VariantType.Int64, ua.VariantType.UInt64,
                ) else float(value) if vt in (ua.VariantType.Float, ua.VariantType.Double) else value)
                node.set_value(ua.Variant(cast, vt))
                return True
            except Exception as e:
                logger.error(f"❌ Error escribiendo {structure_name}.{field_name}: {e}")
                return False

        try:
            return await self._opcua_call(write)
        except Exception:
            return False

    async def _write_alarm_pb(self, alarm_id: str, field_name: str) -> bool:
        try:
            index = int(alarm_id)
        except (ValueError, TypeError):
            return False
        if index < 1:
            return False
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrPbAlarms[{index}].{field_name}"
        ok = await self._ensure_command_client()
        if ok and self.command_client:
            def write_sync():
                try:
                    node = self.command_client.get_node(node_id)
                    node.set_value(ua.Variant(True, ua.VariantType.Boolean))
                    return True
                except Exception as e:
                    logger.debug(f"⚠️ Error escribiendo UI_arrPbAlarms[{index}].{field_name}: {e}")
                    return False
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, write_sync)
        if not self.client:
            return False
        def write():
            try:
                node = self.client.get_node(node_id)
                node.set_value(ua.Variant(True, ua.VariantType.Boolean))
                return True
            except Exception as e:
                logger.debug(f"⚠️ Error escribiendo UI_arrPbAlarms[{index}].{field_name}: {e}")
                return False
        try:
            return await self._opcua_call(write)
        except Exception:
            return False

    async def _read_globalvar_value(self, signal_name: str) -> Optional[Any]:
        """Lee un valor de GlobalOPC.<signal_name>."""
        if not self.connection_status or not self.client:
            return None
        node_id = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{signal_name}"

        def read():
            try:
                node = self.client.get_node(node_id)
                return node.get_value()
            except Exception:
                return None

        try:
            return await self._opcua_call(read)
        except Exception:
            return None

    async def _write_signal_limits(self, signal_id: str, updates: dict) -> dict:
        """Escribe límites en arrLimitsCfg[signal_id].rHH, rH, rL, rLL, rMin, rMax (lectura/escritura directa)."""
        if not self.connection_status or not self.client:
            return {"success": False, "error": "no_connection"}
        cfg = self.signals_config.get(str(signal_id))
        if not isinstance(cfg, dict) or str(cfg.get("type", "")).upper() != "ANALOG":
            return {"success": False, "error": "signal_not_found" if not cfg else "not_analog"}
        try:
            index = int(signal_id)
        except (ValueError, TypeError):
            return {"success": False, "error": "invalid_id"}
        field_map = {"min": "rMin", "max": "rMax", "HH": "rHH", "H": "rH", "L": "rL", "LL": "rLL"}
        write_updates = {field_map[k]: v for k, v in updates.items() if k in field_map and v is not None}
        if not write_updates:
            return {"success": False, "error": "no_values"}
        base = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.{ARR_LIMITS_CFG_NAME}[{index}]"
        for opc_field, value in write_updates.items():
            nid = f"{base}.{opc_field}"
            val = _coerce_float(value)
            if val is None:
                continue

            def write_node(nid=nid, val=val):
                try:
                    node = self.client.get_node(nid)
                    vt = self.opcua_type_cache.get(nid)
                    if vt is None:
                        vt = node.get_data_type_as_variant_type()
                        self.opcua_type_cache[nid] = vt
                    node.set_value(ua.Variant(val, vt))
                    return True
                except Exception:
                    return False

            if not await self._opcua_call(write_node):
                return {"success": False, "error": "write_limits_failed"}
        await self._update_signals_json_limits({str(signal_id): updates})
        return {"success": True}

    async def _write_inhibit(self, alarm_id: str, value: int) -> bool:
        """Escribe inhibit en UI_arrInhibitInput[index]."""
        try:
            index = int(alarm_id)
        except (ValueError, TypeError):
            return False
        if index < 1:
            return False
        nid = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrInhibitInput[{index}]"
        v = bool(int(value))

        def write_node(nid=nid, v=v):
            try:
                node = self.client.get_node(nid)
                vt = self.opcua_type_cache.get(nid)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[nid] = vt
                node.set_value(ua.Variant(v, vt))
                return True
            except Exception:
                return False

        return await self._opcua_call(write_node) if self.connection_status and self.client else False

    async def _write_alarm_delay(self, alarm_id: str, delay_value) -> bool:
        try:
            index = int(alarm_id)
            delay_int = int(delay_value)
        except (ValueError, TypeError):
            return False
        if index < 1:
            return False
        if not await self._write_globalvar("UI_iAlarmIdReq", index):
            return False
        base = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrAlarmsInputCfg[{index}]"
        nid = f"{base}.tOnDelay"

        def write_node(nid=nid, v=delay_int):
            try:
                node = self.client.get_node(nid)
                vt = self.opcua_type_cache.get(nid)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[nid] = vt
                node.set_value(ua.Variant(v, vt))
                return True
            except Exception:
                return False

        if not await self._opcua_call(write_node):
            return False
        await self._write_globalvar("UI_xReqUpdateAlarmsCfg", True)
        for _ in range(15):
            await asyncio.sleep(0.2)
            if await self._read_globalvar_value("UI_xReqUpdateAlarmsCfg") is False:
                break
        return True

    async def _write_alarm_invert(self, alarm_id: str, value: int) -> bool:
        try:
            index = int(alarm_id)
        except (ValueError, TypeError):
            return False
        if index < 1:
            return False
        v = bool(int(value))
        if not await self._write_globalvar("UI_iAlarmIdReq", index):
            return False
        nid = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrAlarmsInputCfg[{index}].xInvert"

        def write_node(nid=nid, v=v):
            try:
                node = self.client.get_node(nid)
                vt = self.opcua_type_cache.get(nid)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[nid] = vt
                node.set_value(ua.Variant(v, vt))
                return True
            except Exception:
                return False

        if not await self._opcua_call(write_node):
            return False
        await self._write_globalvar("UI_xReqUpdateAlarmsCfg", True)
        for _ in range(15):
            await asyncio.sleep(0.2)
            if await self._read_globalvar_value("UI_xReqUpdateAlarmsCfg") is False:
                break
        return True

    async def _write_alarm_category(self, alarm_id: str, value: int) -> bool:
        try:
            index = int(alarm_id)
            category_val = int(value)
        except (ValueError, TypeError):
            return False
        if index < 1 or not (0 <= category_val <= 3):
            return False
        if not await self._write_globalvar("UI_iAlarmIdReq", index):
            return False
        nid = f"ns={OPCUA_NAMESPACE};s={OPCUA_GLOBALVARS_BASE_PATH}.UI_arrAlarmsInputCfg[{index}].eCategory"

        def write_node(nid=nid, v=category_val):
            try:
                node = self.client.get_node(nid)
                vt = self.opcua_type_cache.get(nid)
                if vt is None:
                    vt = node.get_data_type_as_variant_type()
                    self.opcua_type_cache[nid] = vt
                node.set_value(ua.Variant(v, vt))
                return True
            except Exception:
                return False

        if not await self._opcua_call(write_node):
            return False
        await self._write_globalvar("UI_xReqUpdateAlarmsCfg", True)
        for _ in range(15):
            await asyncio.sleep(0.2)
            if await self._read_globalvar_value("UI_xReqUpdateAlarmsCfg") is False:
                break
        return True

    async def _handle_command(self, command: dict, websocket=None):
        """Misma semántica que Display server._handle_command."""
        action = command.get("action")
        # openLimitEdit/closeLimitEdit/resetLimitError: ya no existen en el PLC (solo arrLimitsCfg); ignorar para no fallar
        if action in ("openLimitEdit", "closeLimitEdit", "resetLimitError"):
            return
        if action == "openAlarmEdit":
            aid = command.get("alarmId") or command.get("alarm_id")
            if aid is not None:
                await self._write_globalvar("UI_iAlarmIdReq", int(aid))
            return
        if action == "closeAlarmEdit":
            await self._write_globalvar("UI_iAlarmIdReq", 0)
            return

        if "structure" in command and "field" in command:
            structure = command.get("structure")
            field = command.get("field")
            value = command.get("value", True)
            duration = command.get("duration", 5000)
            await self._write_opcua_value(structure, field, value)
            if duration > 0:

                async def reset_later():
                    await asyncio.sleep(duration / 1000.0)
                    await self._write_opcua_value(structure, field, False)

                asyncio.create_task(reset_later())
            return

        if "alarmPb" in command or "alarm_pb" in command:
            aid = command.get("alarmId") or command.get("alarm_id")
            act = (command.get("alarmPb") or command.get("alarm_pb") or "").strip().lower()
            duration = command.get("duration", ALARM_PB_PULSE_DURATION_MS)
            field_name = "UI_xAckPB" if act in ("ack", "acknowledge", "xackpb") else "UI_xResetPB" if act in ("reset", "xresetpb") else None
            if aid is not None and field_name:
                await self._write_alarm_pb(aid, field_name)
                if duration > 0:
                    asyncio.create_task(asyncio.sleep(duration / 1000.0))
            return

        signal_id = command.get("signalId") or command.get("signal_id")
        if signal_id in (ENGINE_ROOM_ACTIVE_SIGNAL_ID, BRIDGE_ACTIVE_SIGNAL_ID):
            val = command.get("value", 0)
            if val and int(val):
                station_val = ACTIVE_STATION_ENGINE_ROOM if signal_id == ENGINE_ROOM_ACTIVE_SIGNAL_ID else ACTIVE_STATION_BRIDGE
                await self._write_globalvar(UI_I_REQ_ACTIVE_STATION, station_val)
            return

        limit_keys = ["limitHH", "limitH", "limitL", "limitLL", "HH", "H", "L", "LL", "min", "max", "rangeMin", "rangeMax"]
        if signal_id is not None and any(k in command for k in limit_keys):
            updates = {}
            updates["min"] = _coerce_float(command.get("rangeMin") or command.get("min"))
            updates["max"] = _coerce_float(command.get("rangeMax") or command.get("max"))
            updates["HH"] = _coerce_float(command.get("limitHH") or command.get("HH"))
            updates["H"] = _coerce_float(command.get("limitH") or command.get("H"))
            updates["L"] = _coerce_float(command.get("limitL") or command.get("L"))
            updates["LL"] = _coerce_float(command.get("limitLL") or command.get("LL"))
            updates = {k: v for k, v in updates.items() if v is not None}
            if updates:
                result = await self._write_signal_limits(str(signal_id), updates)
                if websocket:
                    try:
                        await websocket.send(json.dumps({
                            "type": "command_response",
                            "command": "signalLimits",
                            "signalId": str(signal_id),
                            **result,
                        }))
                    except Exception:
                        pass
            return

        if "alarmId" in command or "alarm_id" in command:
            aid = command.get("alarmId") or command.get("alarm_id")
            inhibit_value = command.get("inhibit")
            delay_value = command.get("alarmDelay") or command.get("alarm_delay")
            invert_value = command.get("alarmInvert") if "alarmInvert" in command else command.get("xInvert")
            category_value = command.get("alarmCategory") if "alarmCategory" in command else command.get("eCategory")
            if inhibit_value is None and delay_value is None and invert_value is None and category_value is None:
                inhibit_value = command.get("value", 0)
            if inhibit_value is not None:
                await self._write_inhibit(aid, int(inhibit_value))
            if delay_value is not None:
                try:
                    await self._write_alarm_delay(aid, delay_value)
                except Exception:
                    pass
            if invert_value is not None:
                inv_val = 1 if invert_value else 0
                await self._write_alarm_invert(aid, inv_val)
            if category_value is not None:
                try:
                    await self._write_alarm_category(aid, int(category_value))
                except Exception:
                    pass
            return

        if signal_id and isinstance(signal_id, str) and not signal_id.isdigit():
            value = command.get("value", 0)
            mode = str(command.get("mode", "fixed")).lower()
            await self._write_globalvar(signal_id, value)
            if mode == "pulse" and value not in (0, False, "0"):
                async def pulse_reset():
                    await asyncio.sleep(0.5)
                    await self._write_globalvar(signal_id, 0)
                asyncio.create_task(pulse_reset())
            return

    async def send_plc_data(self, websocket, client_station: str = "unknown"):
        """Envía el mismo formato JSON que Display (signals, alarms, plc_status, station_status)."""
        cycle_count = 0
        initial_alarms_sent = False
        last_sent_signals = {}
        last_sent_alarms = {}
        last_sent_inhibit = {}
        last_sent_delay = {}
        last_sent_invert = {}
        last_sent_category = {}

        while self.running:
            try:
                cycle_start = time.time()
                cycle_count += 1
                if self.acquisition_cycle_count == 0:
                    if cycle_count == 1 or cycle_count % 100 == 0:
                        logger.info("[WS] send_plc_data: esperando acquisition_cycle_count>0 (ciclo %d)", cycle_count)
                    await asyncio.sleep(0.1)
                    continue

                async with self.cache_lock:
                    cache = dict(self.signals_cache)
                    alarms_snapshot = dict(self.alarms_cache)
                alarm_inhibit_snapshot = dict(self.alarm_inhibit_cache)
                alarm_delay_snapshot = dict(self.alarm_delay_cache)
                alarm_invert_snapshot = dict(self.alarm_invert_cache)
                alarm_category_snapshot = dict(self.alarm_category_cache)

                if not cache:
                    try:
                        await websocket.send(json.dumps({
                            "signals": {},
                            "alarms": {},
                            "alarms_full": False,
                            "alarm_inhibit": {},
                            "alarm_delay": {},
                            "alarm_invert": {},
                            "alarm_category": {},
                            "client_station": client_station,
                            "plc_status": {"connected": self.connection_status, "ip": PLC_IP, "timestamp": time.time(), "primary_ip": PLC_IP, "secondary_ip": "", "is_switching": False},
                            "station_status": {"id": client_station, "has_watchdog": False, "watchdog_bit": None},
                        }))
                    except Exception:
                        pass
                    await asyncio.sleep(1.0)
                    continue

                send_all_digitals = cycle_count % DIGITAL_RESYNC_INTERVAL_CYCLES == 0
                send_all_alarms = cycle_count % ALARM_RESYNC_INTERVAL_CYCLES == 0
                alarms_full = (not initial_alarms_sent and len(alarms_snapshot) > 0) or send_all_alarms
                if alarms_full and len(alarms_snapshot) > 0:
                    initial_alarms_sent = True

                changed_signals = {}
                if cycle_count == 1:
                    for sid, data in cache.items():
                        changed_signals[sid] = {**data, "timestamp": time.time()}
                        last_sent_signals[sid] = data.get("value")
                else:
                    for sid, data in cache.items():
                        last_val = last_sent_signals.get(sid)
                        cur_val = data.get("value")
                        stype = data.get("type")
                        if (stype == "digital" and send_all_digitals) or last_val is None or last_val != cur_val:
                            changed_signals[sid] = {**data, "timestamp": time.time()}
                            last_sent_signals[sid] = cur_val

                changed_alarms = {}
                changed_inhibit = {}
                changed_delay = {}
                changed_invert = {}
                changed_category = {}
                if cycle_count == 1 and not initial_alarms_sent and len(alarms_snapshot) == 0:
                    changed_inhibit = alarm_inhibit_snapshot.copy()
                    last_sent_inhibit = alarm_inhibit_snapshot.copy()
                    changed_delay = alarm_delay_snapshot.copy()
                    last_sent_delay = alarm_delay_snapshot.copy()
                    changed_invert = alarm_invert_snapshot.copy()
                    last_sent_invert = alarm_invert_snapshot.copy()
                    changed_category = alarm_category_snapshot.copy()
                    last_sent_category = alarm_category_snapshot.copy()
                elif alarms_full and len(alarms_snapshot) > 0:
                    changed_alarms = alarms_snapshot.copy()
                    last_sent_alarms = alarms_snapshot.copy()
                    changed_inhibit = alarm_inhibit_snapshot.copy()
                    last_sent_inhibit = alarm_inhibit_snapshot.copy()
                    changed_delay = alarm_delay_snapshot.copy()
                    last_sent_delay = alarm_delay_snapshot.copy()
                    changed_invert = alarm_invert_snapshot.copy()
                    last_sent_invert = alarm_invert_snapshot.copy()
                    changed_category = alarm_category_snapshot.copy()
                    last_sent_category = alarm_category_snapshot.copy()
                else:
                    for aid, state in alarms_snapshot.items():
                        cur = int(state) if state is not None else 0
                        last = last_sent_alarms.get(aid)
                        if last is not None:
                            try:
                                last = int(last)
                            except (TypeError, ValueError):
                                pass
                        if send_all_alarms or last is None or last != cur:
                            changed_alarms[aid] = cur
                            last_sent_alarms[aid] = cur
                    for aid, v in alarm_inhibit_snapshot.items():
                        if send_all_alarms or last_sent_inhibit.get(aid) != v:
                            changed_inhibit[aid] = v
                            last_sent_inhibit[aid] = v
                    for aid, v in alarm_delay_snapshot.items():
                        if send_all_alarms or last_sent_delay.get(aid) != v:
                            changed_delay[aid] = v
                            last_sent_delay[aid] = v
                    for aid, v in alarm_invert_snapshot.items():
                        if send_all_alarms or last_sent_invert.get(aid) != v:
                            changed_invert[aid] = v
                            last_sent_invert[aid] = v
                    for aid, v in alarm_category_snapshot.items():
                        if send_all_alarms or last_sent_category.get(aid) != v:
                            changed_category[aid] = v
                            last_sent_category[aid] = v

                payload = {
                    "signals": changed_signals,
                    "alarms": changed_alarms,
                    "alarms_full": alarms_full,
                    "alarm_inhibit": changed_inhibit,
                    "alarm_delay": changed_delay,
                    "alarm_invert": changed_invert,
                    "alarm_category": changed_category,
                    "client_station": client_station,
                    "plc_status": {"connected": self.connection_status, "ip": PLC_IP, "timestamp": time.time(), "primary_ip": PLC_IP, "secondary_ip": "", "is_switching": False},
                    "station_status": {"id": client_station, "has_watchdog": client_station in BRIDGE_STATION_CONFIG, "watchdog_bit": BRIDGE_STATION_CONFIG.get(client_station, {}).get("watchdog_index")},
                }
                t_json = time.time()
                payload_str = json.dumps(payload)
                t_after_json = time.time()
                await websocket.send(payload_str)
                elapsed = time.time() - cycle_start
                json_ms = (t_after_json - t_json) * 1000
                send_ms = (time.time() - t_after_json) * 1000
                n_al = len(changed_alarms)
                payload_bytes = len(payload_str.encode("utf-8"))
                # Diagnóstico velocidad: cada 50 ciclos o cuando nos pasamos del intervalo objetivo
                if cycle_count % 50 == 0 or elapsed > BRIDGE_WEBSOCKET_SEND_INTERVAL * 1.2:
                    logger.info(
                        "[PERF] WS ciclo %d: alarms=%d full=%s | payload=%d KB | json=%.0fms send=%.0fms total=%.3fs | target=%.2fs",
                        cycle_count, n_al, alarms_full, payload_bytes // 1024, json_ms, send_ms, elapsed, BRIDGE_WEBSOCKET_SEND_INTERVAL
                    )
                sleep_time = BRIDGE_WEBSOCKET_SEND_INTERVAL - elapsed
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
            except asyncio.CancelledError:
                break
            except websockets.exceptions.ConnectionClosed:
                break
            except Exception as e:
                logger.error(f"❌ send_plc_data: {e}")
                await asyncio.sleep(1.0)

    async def websocket_handler(self, websocket):
        client_address = getattr(websocket, "remote_address", None)
        client_ip = client_address[0] if isinstance(client_address, tuple) else "unknown"
        real_ip = client_ip
        if client_ip == "127.0.0.1" and hasattr(websocket, "request_headers"):
            for h in ("X-Real-IP", "X-Forwarded-For", "X-Client-IP"):
                if h in websocket.request_headers:
                    raw = websocket.request_headers[h].strip()
                    # X-Forwarded-For puede ser "client, proxy1, proxy2"; tomar la primera IP (cliente real)
                    real_ip = raw.split(",")[0].strip() if raw else client_ip
                    break
        station_id = real_ip
        station_name = "Unknown"
        if real_ip in BRIDGE_STATION_CONFIG:
            station_name = BRIDGE_STATION_CONFIG[real_ip].get("name", real_ip)
        else:
            for ip, cfg in BRIDGE_STATION_CONFIG.items():
                if cfg.get("name") == real_ip:
                    station_id = ip
                    station_name = real_ip
                    break

        async with self.websocket_lock:
            self.active_websockets.add(websocket)
            self.station_by_websocket[websocket] = station_id
        logger.info(f"✅ WebSocket conectado: {real_ip} ({station_name}). Total: {len(self.active_websockets)}")

        send_task = asyncio.create_task(self.send_plc_data(websocket, station_id))
        try:
            async for message in websocket:
                try:
                    data = json.loads(message)
                    if isinstance(data, dict) and data.get("type") == "command":
                        await self._handle_command(data.get("data", {}), websocket=websocket)
                except json.JSONDecodeError:
                    pass
                except Exception as e:
                    logger.error(f"❌ Error procesando mensaje: {e}")
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            async with self.websocket_lock:
                self.active_websockets.discard(websocket)
                self.station_by_websocket.pop(websocket, None)
            send_task.cancel()
            try:
                await send_task
            except asyncio.CancelledError:
                pass
            logger.info(f"🔌 WebSocket desconectado: {station_id}. Total: {len(self.active_websockets)}")

    async def start(self):
        """Inicia el bridge: conexión PLC, suscripciones, loop de adquisición, WebSocket server."""
        self.running = True
        self._event_loop = asyncio.get_event_loop()
        logger.info("🚀 === PUENTE OPC UA (Server) ===")
        logger.info(f"   PLC: {ENDPOINT}")
        logger.info(f"   WebSocket: 0.0.0.0:{BRIDGE_WEBSOCKET_PORT}")
        logger.info(f"   Adquisición: subscriptions + polling fallback cada {POLL_INTERVAL}s")
        logger.info("")

        ok = await self._event_loop.run_in_executor(None, self._create_client)
        if not ok:
            logger.warning("⚠️ No se pudo conectar al PLC. El bridge seguirá intentando en el loop.")
        else:
            asyncio.create_task(self._setup_subscriptions_async())
            await self._ensure_command_client()
            if self.command_client:
                logger.info("✅ Conexión dedicada comandos (Mute/Ack/Reset) lista")

        self.acquisition_task = asyncio.create_task(self._acquisition_loop())
        self.watchdog_task = asyncio.create_task(self._watchdog_loop())
        self.alarm_fast_read_task = asyncio.create_task(self._alarm_fast_read_loop())

        async with websockets.serve(
            self.websocket_handler,
            "0.0.0.0",
            BRIDGE_WEBSOCKET_PORT,
            ping_interval=20,
            ping_timeout=10,
        ):
            logger.info(f"✅ Bridge WebSocket: ws://0.0.0.0:{BRIDGE_WEBSOCKET_PORT}")
            if BRIDGE_STATION_CONFIG:
                parts = sorted(BRIDGE_STATION_CONFIG.items(), key=lambda x: (x[1].get('watchdog_index') or 0, x[0]))
                idx_line = ", ".join(f"{ip}→{c.get('watchdog_index')} ({c.get('name', ip)})" for ip, c in parts)
                logger.info(f"   BRIDGE_STATIONS índices (4-11=paneles): {idx_line}")
            logger.info("   (Watchdogs paneles = verde solo para IPs con WebSocket activo a este puente; ver log «Watchdog paneles: escribiendo para»)")
            await self._shutdown.wait()

    def stop(self):
        self.running = False
        self._shutdown.set()
        if self.acquisition_task:
            self.acquisition_task.cancel()
        if self.watchdog_task:
            self.watchdog_task.cancel()
        if self.alarm_fast_read_task:
            self.alarm_fast_read_task.cancel()
        self._close_client()
        logger.info("🛑 Bridge detenido")
