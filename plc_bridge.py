"""
Puente Modbus TCP: única conexión al PLC, lectura de señales/alarmas/inhibit y servidor WebSocket
con el mismo protocolo que Display. Sustituye el anterior puente OPC UA.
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
import tempfile
from typing import Dict, Optional, Any, Callable

import websockets

from config import (
    PLC_IP,
    PLC_IPS,
    PLC_PRIMARY_IP,
    PLC_BACKUP_IP,
    MODBUS_PLC_PORT,
    MODBUS_ALARM_PORT,
    USE_SIGNAL_ID_AS_INDEX,
    POLL_INTERVAL,
    RECONNECT_INITIAL_DELAY_SEC,
    RECONNECT_MAX_DELAY_SEC,
    BRIDGE_WEBSOCKET_PORT,
    BRIDGE_WEBSOCKET_SEND_INTERVAL,
    BRIDGE_MAX_STALE_SEC,
    BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES,
    DIGITAL_RESYNC_INTERVAL_CYCLES,
    ALARM_RESYNC_INTERVAL_CYCLES,
    BRIDGE_STATION_CONFIG,
    RUNTIME_CONFIG_DB_PATH,
    ANALOG_POLL_INTERVAL_SEC,
)
from modbus_client import (
    ModbusClient,
    build_signal_address_map,
    combine_high_low_words_to_float,
)
from alarm_runtime_store import AlarmRuntimeStore

logger = logging.getLogger(__name__)

# Watchdog: índice 0-based en array (2 = Server, 3-10 = paneles 15004-15011)
SYS_WATCHDOG_SIGNAL_ID_BASE = 15001
SERVER_WATCHDOG_INDEX = 2  # Server = 15003
WATCHDOG_NODEID_INDEX_1BASED = True

SIGNALS_FILE = os.path.join(os.path.dirname(__file__), "signals.json")
THIRD_PARTIES_FILE = os.path.join(os.path.dirname(__file__), "thirdParties.json")
ALARMS_FILE = os.path.join(os.path.dirname(__file__), "alarms.json")
EVENTS_FILE = os.path.join(os.path.dirname(__file__), "events.json")
DEVICES_FILE = os.path.join(os.path.dirname(__file__), "devices.json")
LIMITS_SYNC_INTERVAL_CYCLES = 50
ALARM_DELAY_POLL_INTERVAL = 15
ALARM_PB_PULSE_DURATION_MS = 500
INHIBIT_FIXED_COMMAND_REGISTER = 2
INHIBIT_FIXED_COMMAND_BIT = 0
INHIBIT_FIXED_ALARM_ID_REGISTER = 1
INHIBIT_ALARM_ID_PULSE_MS = 200
CATEGORY_FIXED_COMMAND_REGISTER = 3
DELAY_FIXED_COMMAND_REGISTER = 4
EXTRA_GLOBALVAR_SIGNALS = []  # Con Modbus se pueden mapear por dirección si el PLC los expone
ENGINE_ROOM_ACTIVE_SIGNAL_ID = "engine_room_active"
BRIDGE_ACTIVE_SIGNAL_ID = "bridge_active"
ACTIVE_STATION_ENGINE_ROOM = 4
ACTIVE_STATION_BRIDGE = 5
UI_I_REQ_ACTIVE_STATION = "UI_iReqActiveStation"

# Arrays de terceros. Solo se usan alarms, signals, events y devices.
THIRD_PARTY_ARRAYS = []


def _coerce_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _category_to_type(value: int) -> str:
    if int(value) == 1:
        return "Alarm"
    if int(value) == 2:
        return "Warning"
    if int(value) == 3:
        return "Caution"
    return "Alarm"


def load_signals_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def load_alarms_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def load_events_config(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def atomic_write_json(path: str, payload: dict) -> None:
    """
    Escritura atómica de JSON: tmp + fsync + replace.
    Evita archivos parciales ante reinicios/cortes.
    """
    target_dir = os.path.dirname(path) or "."
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass
        raise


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
        return fv, "analog", 1
    if signal_type == "word":
        if _is_float32_msw_entry(entry):
            if index + 1 < len(array_values):
                fv = _decode_float32_from_words(array_values[index], array_values[index + 1])
                if fv is not None:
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
        return fv, "analog", 1
    return None


class PLCBridge:
    """
    Un único cliente Modbus TCP al PLC; mantiene cachés (señales, alarmas, inhibit, etc.)
    y sirve WebSocket con el mismo protocolo que Display para que los paneles lean desde aquí.
    """

    def __init__(self, historian: Optional[Any] = None):
        self.historian = historian  # AlarmMonitor en modo solo-histórico (opcional)
        self.connection_status = False
        signals_main = load_signals_config(SIGNALS_FILE)
        third_parties = load_signals_config(THIRD_PARTIES_FILE) if os.path.isfile(THIRD_PARTIES_FILE) else {}
        self.signals_config = {**signals_main, **third_parties}
        self.devices_config = load_signals_config(DEVICES_FILE) if os.path.isfile(DEVICES_FILE) else {}
        self.alarms_config = load_alarms_config(ALARMS_FILE)
        self.events_config = load_events_config(EVENTS_FILE)
        self.runtime_store = AlarmRuntimeStore(RUNTIME_CONFIG_DB_PATH)
        self.runtime_store.bootstrap_from_alarms_json(self.alarms_config)
        logger.info(
            "[CONFIG] Runtime files: alarms=%s module=%s cwd=%s",
            os.path.abspath(ALARMS_FILE),
            __file__,
            os.getcwd(),
        )
        logger.info(
            "[CONFIG] Runtime DB: %s",
            os.path.abspath(RUNTIME_CONFIG_DB_PATH),
        )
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
            key = array_cfg["key"]
            self.third_party_arrays[key] = {
                "key": key,
                "index_map": index_map,
                "array_size": array_size,
            }

        signal_entries = build_signal_address_map(self.signals_config)
        self.modbus = ModbusClient(
            host=PLC_IPS[0] if PLC_IPS else PLC_IP,
            port=MODBUS_PLC_PORT,
            alarm_port=MODBUS_ALARM_PORT,
            signal_entries=signal_entries,
        )
        self._plc_ips = list(PLC_IPS) if PLC_IPS else [PLC_IP]
        self._current_plc_index = 0

        self.signals_cache: Dict[str, dict] = {}
        self.alarms_cache: Dict[str, int] = {}
        self.alarm_inhibit_cache: Dict[str, Any] = {}
        self.alarm_delay_cache: Dict[str, int] = {}
        self.alarm_invert_cache: Dict[str, int] = {}
        self.alarm_category_cache: Dict[str, int] = {}
        self.alarm_config_version: int = 1
        self.config_health: Dict[str, Any] = {
            "alarm_config_version": int(self.alarm_config_version),
            "last_persist_db_ts": None,
            "last_persist_json_ts": None,
            "last_persist_db_status": "unknown",
            "last_persist_json_status": "unknown",
            "last_persist_db_error": None,
            "last_persist_json_error": None,
            "last_runtime_db_path": os.path.abspath(RUNTIME_CONFIG_DB_PATH),
            "last_alarms_file_path": os.path.abspath(ALARMS_FILE),
            "write_queue_size": 0,
            "updated_at_ts": time.time(),
        }

        self.cache_lock = asyncio.Lock()
        self.acquisition_cycle_count = 0
        self._first_cycle_done = False
        self.signals_file_lock = asyncio.Lock()
        self.alarms_file_lock = asyncio.Lock()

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

        self.bootstrap_done = asyncio.Event()
        self._last_analog_historian_ts = 0.0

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
        # Runtime editable fields (inhibit/delay/category) salen de DB.
        try:
            runtime_rows = self.runtime_store.get_all()
            for aid, row in runtime_rows.items():
                self.alarm_inhibit_cache[aid] = 1 if int(row.get("inhibit", 0)) else 0
                self.alarm_delay_cache[aid] = max(0, int(row.get("delay", 0)))
                c = int(row.get("category", 1))
                self.alarm_category_cache[aid] = c if c in (1, 2, 3) else 1
        except Exception as exc:
            logger.warning("[CONFIG] Runtime DB load failed: %s", exc)

    def _close_client(self):
        self.bootstrap_done.clear()
        self.connection_status = False
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self.modbus.disconnect(), loop=loop)
            else:
                loop.run_until_complete(self.modbus.disconnect())
        except Exception:
            pass

    async def _create_client(self) -> bool:
        await self.modbus.disconnect()
        await asyncio.sleep(0.5)
        # Failover: intentar primero el PLC actual, luego el resto (primario → respaldo)
        for i in range(len(self._plc_ips)):
            idx = (self._current_plc_index + i) % len(self._plc_ips)
            self.modbus.host = self._plc_ips[idx]
            ok = await self.modbus.connect()
            if ok:
                self.connection_status = self.modbus.connection_status
                self.reconnect_attempts = 0
                self._current_plc_index = idx
                if i > 0:
                    logger.info("Failover PLC: conectado a %s (respaldo)", self.modbus.host)
                else:
                    logger.info("Modbus conectado PLC %s:%s", self.modbus.host, MODBUS_PLC_PORT)
                return True
            logger.info("Modbus conexión fallida %s:%s", self.modbus.host, MODBUS_PLC_PORT)
        self.connection_status = False
        return False

    def _compute_reconnect_delay(self) -> float:
        base = RECONNECT_INITIAL_DELAY_SEC * (1.8 ** max(self.reconnect_attempts - 1, 0))
        delay = min(base, RECONNECT_MAX_DELAY_SEC)
        jitter = delay * 0.2
        return delay + random.uniform(-jitter, jitter)


    async def _read_real_values_array(self) -> Dict[str, dict]:
        """Lee señales vía Modbus (mismo formato que antes con OPC UA)."""
        if not self.connection_status or not self.modbus.client:
            return {}
        self.connection_status = self.modbus.connection_status
        return await self.modbus.read_signals()

    async def _read_arr_limits_cfg_async(self) -> Dict[str, dict]:
        """Con Modbus los límites se mantienen en signals.json; opcional mapear desde holding si el PLC los expone."""
        return {}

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
            except Exception:
                pass

    async def _read_alarm_array(self) -> Dict[str, int]:
        if not self.connection_status:
            return {}
        self.connection_status = self.modbus.connection_status
        return await self.modbus.read_alarm_array()

    async def _read_inhibit_fbk(self) -> Dict[str, Any]:
        """Lee inhibit desde holding Modbus."""
        if not self.connection_status:
            return {}
        self.connection_status = self.modbus.connection_status
        return await self.modbus.read_inhibit_array()

    async def _read_sys_watchdog_array_async(self) -> Dict[str, int]:
        """Con Modbus se puede leer desde holding si el PLC expone el array; por ahora retornamos vacío."""
        return {}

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
        """Con Modbus delay/invert/category se mantienen desde alarms.json."""
        return

    async def _read_events_array(self) -> Dict[str, int]:
        """Con Modbus eventos se pueden mapear por dirección si el PLC los expone."""
        return {}

    async def _read_active_station(self):
        """Con Modbus se puede mapear por dirección si el PLC expone estación activa."""
        return

    async def _read_pump_hours(self) -> Dict[str, dict]:
        """Con Modbus bombas se pueden mapear por dirección si el PLC las expone."""
        return {}

    async def _read_third_party_array_async(self, array_key: str) -> Dict[str, dict]:
        """Con Modbus arrays de terceros se pueden mapear por dirección si el PLC los expone."""
        return {}

    async def _read_extra_globalvar_signals_async(self) -> Dict[str, dict]:
        """Con Modbus señales globales se pueden mapear por dirección si se configuran."""
        return {}

    def _queue_subscription_update(self, signal_id: str, value: Any, signal_type: str, description: str, timestamp: float, raw_value: Any = None):
        pass  # Modbus: sin suscripciones

    def _bump_alarm_config_version(self) -> int:
        self.alarm_config_version += 1
        self.config_health["alarm_config_version"] = int(self.alarm_config_version)
        self.config_health["updated_at_ts"] = time.time()
        return self.alarm_config_version

    def _set_config_health_db(self, status: str, error: Optional[str] = None) -> None:
        now = time.time()
        self.config_health["last_persist_db_ts"] = now
        self.config_health["last_persist_db_status"] = status
        self.config_health["last_persist_db_error"] = error
        self.config_health["updated_at_ts"] = now

    def _set_config_health_json(self, status: str, error: Optional[str] = None) -> None:
        now = time.time()
        self.config_health["last_persist_json_ts"] = now
        self.config_health["last_persist_json_status"] = status
        self.config_health["last_persist_json_error"] = error
        self.config_health["updated_at_ts"] = now

    def _get_alarm_config_health(self) -> Dict[str, Any]:
        return {
            "success": True,
            "alarm_config_version": int(self.alarm_config_version),
            "last_persist_db_ts": self.config_health.get("last_persist_db_ts"),
            "last_persist_json_ts": self.config_health.get("last_persist_json_ts"),
            "last_persist_db_status": self.config_health.get("last_persist_db_status"),
            "last_persist_json_status": self.config_health.get("last_persist_json_status"),
            "last_persist_db_error": self.config_health.get("last_persist_db_error"),
            "last_persist_json_error": self.config_health.get("last_persist_json_error"),
            "last_runtime_db_path": self.config_health.get("last_runtime_db_path"),
            "last_alarms_file_path": self.config_health.get("last_alarms_file_path"),
            "write_queue_size": int(self.config_health.get("write_queue_size", 0) or 0),
            "updated_at_ts": self.config_health.get("updated_at_ts"),
        }

    def datachange_notification(self, node, val, data):
        pass  # Modbus: sin suscripciones OPC UA

    async def _acquisition_loop(self):
        cycle = 0
        while self.running:
            try:
                cycle_start_t = time.time()
                read_elapsed = 0.0
                cycle += 1
                self.acquisition_cycle_count = cycle

                if not self.connection_status:
                    delay = 0 if self.reconnect_attempts == 0 else self._compute_reconnect_delay()
                    self.reconnect_attempts += 1
                    if delay > 0:
                        await asyncio.sleep(delay)
                    ok = await self._create_client()
                    if not ok:
                        continue
                    self.bootstrap_done.set()

                # Lectura en paralelo: señales + alarmas + inhibit (misma conexión, menos tiempo por ciclo)
                t_read_start = time.time()
                signals_task = asyncio.create_task(self._read_real_values_array())
                alarms_task = asyncio.create_task(self._read_alarm_array())
                inhib_task = asyncio.create_task(self._read_inhibit_fbk())
                signals_from_plc, alarms, inhib = await asyncio.gather(signals_task, alarms_task, inhib_task)

                if signals_from_plc:
                    async with self.cache_lock:
                        for k, v in signals_from_plc.items():
                            self.signals_cache[k] = v

                if alarms:
                    async with self.cache_lock:
                        self.alarms_cache = {**self.alarms_cache, **alarms}
                    # Historiador en segundo plano: no bloquear el ciclo para que signals_cache
                    # se actualice cada POLL_INTERVAL y el Display reciba valores en tiempo real
                    if self.historian and hasattr(self.historian, "process_alarm_update"):
                        asyncio.create_task(self.historian.process_alarm_update(alarms))

                if inhib:
                    self.alarm_inhibit_cache.update(inhib)

                # Eventos (para historiador) — en segundo plano para no bloquear ciclo
                events = await self._read_events_array()
                if events and self.historian and hasattr(self.historian, "process_event_update"):
                    asyncio.create_task(self.historian.process_event_update(events))

                # Analógicas para historiador (analog_history): cada ANALOG_POLL_INTERVAL_SEC
                now_ts = time.time()
                if (
                    self.historian
                    and hasattr(self.historian, "process_analog_update")
                    and (now_ts - self._last_analog_historian_ts) >= ANALOG_POLL_INTERVAL_SEC
                ):
                    self._last_analog_historian_ts = now_ts
                    async with self.cache_lock:
                        analog_dict = {}
                        for sid, data in self.signals_cache.items():
                            if isinstance(data, dict) and data.get("type") == "analog":
                                v = data.get("value")
                                if v is not None:
                                    try:
                                        analog_dict[str(sid)] = float(v)
                                    except (TypeError, ValueError):
                                        pass
                    if analog_dict:
                        asyncio.create_task(self.historian.process_analog_update(analog_dict))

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
                except Exception:
                    pass

                # Bombas (cada 10 ciclos)
                if cycle % 10 == 0:
                    pump = await self._read_pump_hours()
                    if pump:
                        async with self.cache_lock:
                            for k, v in pump.items():
                                self.signals_cache[k] = v

                # Arrays de terceros cada N ciclos (THIRD_PARTY_ARRAYS vacío = solo signals)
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
                        except Exception:
                            pass

                # Señales sueltas GlobalOPC (xHarbourModeFbk, xPLC_A_ComWatchdog, etc.) cada 5 ciclos
                if cycle % 5 == 0 and EXTRA_GLOBALVAR_SIGNALS:
                    try:
                        extra_signals = await self._read_extra_globalvar_signals_async()
                        if extra_signals:
                            async with self.cache_lock:
                                for sid, data in extra_signals.items():
                                    self.signals_cache[sid] = data
                    except Exception:
                        pass

                # Alarm config (delay/invert/category) cada N ciclos (pesado)
                if cycle % max(1, int(ALARM_DELAY_POLL_INTERVAL / POLL_INTERVAL)) == 0:
                    await self._read_alarm_config_snapshot()

                # Límites desde arrLimitsCfg: cada LIMITS_SYNC_INTERVAL_CYCLES para no sobrecargar el PLC
                if cycle % LIMITS_SYNC_INTERVAL_CYCLES == 0:
                    try:
                        limits_from_plc = await self._read_arr_limits_cfg_async()
                        if limits_from_plc:
                            await self._update_signals_json_limits(limits_from_plc)
                    except Exception:
                        pass

                if not self._first_cycle_done and (signals_from_plc or alarms):
                    self._first_cycle_done = True
                cycle_elapsed = time.time() - cycle_start_t
                sleep_time = POLL_INTERVAL - cycle_elapsed
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.connection_status = False
                await asyncio.sleep(POLL_INTERVAL)

    async def _watchdog_loop(self):
        """Escribe watchdog vía Modbus (holding): Server en índice 2, paneles según BRIDGE_STATION_CONFIG."""
        while self.running:
            await asyncio.sleep(1)
            if not self.connection_status or not self.modbus.client:
                continue
            self.watchdog_toggle[SERVER_WATCHDOG_INDEX] = not self.watchdog_toggle.get(SERVER_WATCHDOG_INDEX, False)
            server_val = self.watchdog_toggle[SERVER_WATCHDOG_INDEX]
            if not getattr(self, "_server_watchdog_logged", False):
                self._server_watchdog_logged = True
            await self.modbus.write_watchdog(SERVER_WATCHDOG_INDEX, server_val)
            async with self.websocket_lock:
                stations = set(self.station_by_websocket.values())
            if not getattr(self, "_watchdog_panels_log_count", None):
                self._watchdog_panels_log_count = 0
            self._watchdog_panels_log_count += 1
            for station_id in stations:
                cfg = BRIDGE_STATION_CONFIG.get(station_id)
                if not cfg:
                    continue
                wd_idx = cfg.get("watchdog_index")
                if wd_idx is None:
                    continue
                index_0based = wd_idx - 1 if WATCHDOG_NODEID_INDEX_1BASED else wd_idx
                self.watchdog_toggle[wd_idx] = not self.watchdog_toggle.get(wd_idx, False)
                await self.modbus.write_watchdog(index_0based, self.watchdog_toggle[wd_idx])

    async def _write_globalvar(self, signal_name: str, value: Any) -> bool:
        """Con Modbus no hay globalvar por nombre; se puede mapear por dirección si se configura."""
        return False

    async def _write_opcua_value(self, structure_name: str, field_name: str, value: Any) -> bool:
        """Con Modbus (bombas) se puede mapear por dirección si se configura."""
        return False

    async def _write_alarm_pb(self, alarm_id: str, field_name: str) -> bool:
        """Pulso ack/reset vía Modbus holding."""
        return await self.modbus.write_alarm_pb(alarm_id, field_name)

    async def _read_globalvar_value(self, signal_name: str) -> Optional[Any]:
        """Con Modbus no hay globalvar por nombre."""
        return None

    async def _write_signal_limits(self, signal_id: str, updates: dict) -> dict:
        """Persiste límites en signals.json; con Modbus el PLC puede no exponer arrLimitsCfg."""
        cfg = self.signals_config.get(str(signal_id))
        if not isinstance(cfg, dict) or str(cfg.get("type", "")).upper() != "ANALOG":
            return {"success": False, "error": "signal_not_found" if not cfg else "not_analog"}
        await self._update_signals_json_limits({str(signal_id): updates})
        return {"success": True}

    def _persist_runtime_db(
        self,
        alarm_id: str,
        *,
        inhibit: Optional[int] = None,
        delay: Optional[int] = None,
        category: Optional[int] = None,
    ) -> bool:
        try:
            self.runtime_store.upsert_alarm(
                str(alarm_id),
                inhibit=inhibit,
                delay=delay,
                category=category,
                updated_by="hmi",
            )
            logger.info(
                "[RUNTIME_DB] Persist OK alarmId=%s inhibit=%s delay=%s category=%s db=%s",
                alarm_id,
                inhibit,
                delay,
                category,
                os.path.abspath(RUNTIME_CONFIG_DB_PATH),
            )
            self._set_config_health_db("ok")
            return True
        except Exception as exc:
            logger.warning(
                "[RUNTIME_DB] Persist FAIL alarmId=%s inhibit=%s delay=%s category=%s error=%s",
                alarm_id,
                inhibit,
                delay,
                category,
                exc,
            )
            self._set_config_health_db("error", str(exc))
            return False

    async def _persist_alarm_inhibit(self, alarm_id: str, value: int) -> bool:
        """Actualiza alarms.json con el inhibit más reciente."""
        alarm_key = str(alarm_id)
        inhibit_value = 1 if int(value) else 0
        if not self._persist_runtime_db(alarm_key, inhibit=inhibit_value):
            return False
        async with self.alarms_file_lock:
            current = load_alarms_config(ALARMS_FILE)
            cfg = current.get(alarm_key)
            if not isinstance(cfg, dict):
                logger.warning(
                    "[INHIBIT] Persistencia omitida: alarma %s no existe en alarms.json",
                    alarm_key,
                )
                return False
            if int(cfg.get("inhibit", 0) or 0) == inhibit_value:
                logger.debug(
                    "[INHIBIT] Persistencia sin cambios: alarmId=%s inhibit=%s",
                    alarm_key,
                    inhibit_value,
                )
                self._set_config_health_json("noop")
                return True
            cfg["inhibit"] = inhibit_value
            try:
                atomic_write_json(ALARMS_FILE, current)
                self.alarms_config = current
                self._set_config_health_json("ok")
                logger.info(
                    "[INHIBIT] Persistencia OK: alarmId=%s inhibit=%s archivo=%s",
                    alarm_key,
                    inhibit_value,
                    ALARMS_FILE,
                )
                return True
            except Exception as exc:
                logger.warning(
                    "[INHIBIT] Persistencia FALLA: alarmId=%s inhibit=%s error=%s",
                    alarm_key,
                    inhibit_value,
                    exc,
                )
                self._set_config_health_json("error", str(exc))
                return False

    async def _persist_alarm_category(self, alarm_id: str, value: int) -> bool:
        """Actualiza alarms.json con el category/type más reciente."""
        alarm_key = str(alarm_id)
        category_value = int(value)
        if category_value not in (1, 2, 3):
            return False
        if not self._persist_runtime_db(alarm_key, category=category_value):
            return False
        type_value = _category_to_type(category_value)
        async with self.alarms_file_lock:
            current = load_alarms_config(ALARMS_FILE)
            cfg = current.get(alarm_key)
            if not isinstance(cfg, dict):
                logger.warning(
                    "[CATEGORY] Persistencia omitida: alarma %s no existe en alarms.json",
                    alarm_key,
                )
                return False
            if str(cfg.get("type", "")).strip().lower() == type_value.lower():
                logger.debug(
                    "[CATEGORY] Persistencia sin cambios: alarmId=%s category=%s type=%s",
                    alarm_key,
                    category_value,
                    type_value,
                )
                self._set_config_health_json("noop")
                return True
            cfg["type"] = type_value
            try:
                atomic_write_json(ALARMS_FILE, current)
                self.alarms_config = current
                self._set_config_health_json("ok")
                logger.info(
                    "[CATEGORY] Persistencia OK: alarmId=%s category=%s type=%s archivo=%s",
                    alarm_key,
                    category_value,
                    type_value,
                    ALARMS_FILE,
                )
                return True
            except Exception as exc:
                logger.warning(
                    "[CATEGORY] Persistencia FALLA: alarmId=%s category=%s error=%s",
                    alarm_key,
                    category_value,
                    exc,
                )
                self._set_config_health_json("error", str(exc))
                return False

    async def _persist_alarm_delay(self, alarm_id: str, value: int) -> bool:
        """Actualiza alarms.json con el delay más reciente."""
        alarm_key = str(alarm_id)
        delay_value = max(0, int(value))
        if not self._persist_runtime_db(alarm_key, delay=delay_value):
            return False
        async with self.alarms_file_lock:
            current = load_alarms_config(ALARMS_FILE)
            cfg = current.get(alarm_key)
            if not isinstance(cfg, dict):
                logger.warning(
                    "[DELAY] Persistencia omitida: alarma %s no existe en alarms.json",
                    alarm_key,
                )
                return False
            if int(cfg.get("delay", 0) or 0) == delay_value:
                logger.debug(
                    "[DELAY] Persistencia sin cambios: alarmId=%s delay=%s",
                    alarm_key,
                    delay_value,
                )
                self._set_config_health_json("noop")
                return True
            cfg["delay"] = delay_value
            try:
                atomic_write_json(ALARMS_FILE, current)
                self.alarms_config = current
                self._set_config_health_json("ok")
                logger.info(
                    "[DELAY] Persistencia OK: alarmId=%s delay=%s archivo=%s",
                    alarm_key,
                    delay_value,
                    ALARMS_FILE,
                )
                return True
            except Exception as exc:
                logger.warning(
                    "[DELAY] Persistencia FALLA: alarmId=%s delay=%s error=%s",
                    alarm_key,
                    delay_value,
                    exc,
                )
                self._set_config_health_json("error", str(exc))
                return False

    async def _write_alarm_edit_config(
        self,
        alarm_id: str,
        *,
        category_value: Optional[int] = None,
        delay_value: Optional[int] = None,
    ) -> bool:
        """
        Escritura de edición de alarma en puerto 503:
        - HR3 = category (fixed) si aplica
        - HR4 = delay (fixed) si aplica
        - HR1 = alarm_id (pulse) para aplicar cambios
        """
        if not self.connection_status:
            return False
        try:
            aid = int(alarm_id)
            if aid < 1:
                return False
        except (ValueError, TypeError):
            return False

        has_category = category_value is not None
        has_delay = delay_value is not None
        if not has_category and not has_delay:
            return True

        if has_category:
            category_value = int(category_value)
            if category_value not in (1, 2, 3):
                return False
            ok_category = await self.modbus.write_holding_register_alarm(
                CATEGORY_FIXED_COMMAND_REGISTER,
                category_value,
            )
            logger.debug(
                "[ALARM_EDIT] Paso category HR%s=%s -> %s",
                CATEGORY_FIXED_COMMAND_REGISTER,
                category_value,
                "OK" if ok_category else "FALLO",
            )
            if not ok_category:
                return False

        if has_delay:
            delay_value = max(0, int(delay_value))
            ok_delay = await self.modbus.write_holding_register_alarm(
                DELAY_FIXED_COMMAND_REGISTER,
                delay_value,
            )
            logger.debug(
                "[ALARM_EDIT] Paso delay HR%s=%s -> %s",
                DELAY_FIXED_COMMAND_REGISTER,
                delay_value,
                "OK" if ok_delay else "FALLO",
            )
            if not ok_delay:
                return False

        ok_alarm = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
        )
        logger.debug(
            "[ALARM_EDIT] Paso apply HR%s=%s -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
            "OK" if ok_alarm else "FALLO",
        )
        if not ok_alarm:
            return False

        await asyncio.sleep(INHIBIT_ALARM_ID_PULSE_MS / 1000.0)
        ok_alarm_reset = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            0,
        )
        logger.debug(
            "[ALARM_EDIT] Paso apply reset HR%s=0 (%sms) -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            INHIBIT_ALARM_ID_PULSE_MS,
            "OK" if ok_alarm_reset else "FALLO",
        )
        if not ok_alarm_reset:
            return False

        if has_category:
            self.alarm_category_cache[str(aid)] = int(category_value)
            await self._persist_alarm_category(str(aid), int(category_value))
        if has_delay:
            self.alarm_delay_cache[str(aid)] = int(delay_value)
            await self._persist_alarm_delay(str(aid), int(delay_value))
        new_version = self._bump_alarm_config_version()
        logger.info("[CONFIG_SYNC] alarm_config_version=%s", new_version)
        return True

    async def _write_inhibit(self, alarm_id: str, value: int) -> bool:
        """
        Escritura fija de inhibit por puerto de alarmas (503):
        1) HR2 bit0 = inhibit (fixed)
        2) HR1 = alarm_id (fixed)
        """
        if not self.connection_status:
            logger.warning(
                "[INHIBIT] Escritura cancelada: sin conexion PLC alarmId=%s value=%s",
                alarm_id,
                value,
            )
            return False
        try:
            aid = int(alarm_id)
            if aid < 1:
                logger.warning(
                    "[INHIBIT] Escritura cancelada: alarmId invalido=%s",
                    alarm_id,
                )
                return False
        except (ValueError, TypeError):
            logger.warning(
                "[INHIBIT] Escritura cancelada: alarmId no numerico=%s",
                alarm_id,
            )
            return False

        inhibit_value = 1 if int(value) else 0
        logger.info(
            "[INHIBIT] Inicio toggle alarmId=%s inhibit=%s (fixed: HR2.bit0 + HR1)",
            aid,
            inhibit_value,
        )
        ok_bit = await self.modbus.write_holding_bit_alarm(
            INHIBIT_FIXED_COMMAND_REGISTER,
            INHIBIT_FIXED_COMMAND_BIT,
            inhibit_value,
        )
        logger.debug(
            "[INHIBIT] Paso1 HR%s.bit%s=%s -> %s",
            INHIBIT_FIXED_COMMAND_REGISTER,
            INHIBIT_FIXED_COMMAND_BIT,
            inhibit_value,
            "OK" if ok_bit else "FALLO",
        )
        if not ok_bit:
            return False

        ok_alarm = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
        )
        logger.debug(
            "[INHIBIT] Paso2 HR%s=%s -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
            "OK" if ok_alarm else "FALLO",
        )
        if not ok_alarm:
            return False
        await asyncio.sleep(INHIBIT_ALARM_ID_PULSE_MS / 1000.0)
        ok_alarm_reset = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            0,
        )
        logger.debug(
            "[INHIBIT] Paso2b HR%s=0 (pulse reset %sms) -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            INHIBIT_ALARM_ID_PULSE_MS,
            "OK" if ok_alarm_reset else "FALLO",
        )
        if not ok_alarm_reset:
            return False

        self.alarm_inhibit_cache[str(aid)] = inhibit_value
        persisted = await self._persist_alarm_inhibit(str(aid), inhibit_value)
        new_version = self._bump_alarm_config_version()
        logger.info("[CONFIG_SYNC] alarm_config_version=%s", new_version)
        logger.info(
            "[INHIBIT] Resultado final alarmId=%s inhibit=%s plc=OK persist=%s",
            aid,
            inhibit_value,
            "OK" if persisted else "FALLO",
        )
        return True

    async def _write_alarm_delay(self, alarm_id: str, delay_value) -> bool:
        """Escribe delay en HR4 (fixed) y aplica con HR1 (pulse)."""
        try:
            delay_int = int(delay_value)
        except (TypeError, ValueError):
            return False
        return await self._write_alarm_edit_config(
            alarm_id,
            delay_value=delay_int,
        )

    async def _write_alarm_invert(self, alarm_id: str, value: int) -> bool:
        """Con Modbus invert se puede mapear por dirección si el PLC lo expone."""
        return False

    async def _write_alarm_category(self, alarm_id: str, value: int) -> bool:
        """
        Escritura fija de category por puerto de alarmas (503):
        1) HR3 = category (1=Alarm, 2=Warning, 3=Caution)
        2) HR1 = alarm_id (pulse)
        """
        if not self.connection_status:
            logger.warning(
                "[CATEGORY] Escritura cancelada: sin conexion PLC alarmId=%s value=%s",
                alarm_id,
                value,
            )
            return False
        try:
            aid = int(alarm_id)
            if aid < 1:
                logger.warning(
                    "[CATEGORY] Escritura cancelada: alarmId invalido=%s",
                    alarm_id,
                )
                return False
        except (ValueError, TypeError):
            logger.warning(
                "[CATEGORY] Escritura cancelada: alarmId no numerico=%s",
                alarm_id,
            )
            return False
        try:
            category_value = int(value)
        except (ValueError, TypeError):
            return False
        if category_value not in (1, 2, 3):
            logger.warning(
                "[CATEGORY] Escritura cancelada: category invalida=%s (alarmId=%s)",
                value,
                aid,
            )
            return False

        logger.info(
            "[CATEGORY] Inicio save alarmId=%s category=%s (fixed: HR3 + HR1 pulse)",
            aid,
            category_value,
        )
        ok_category = await self.modbus.write_holding_register_alarm(
            CATEGORY_FIXED_COMMAND_REGISTER,
            category_value,
        )
        logger.debug(
            "[CATEGORY] Paso1 HR%s=%s -> %s",
            CATEGORY_FIXED_COMMAND_REGISTER,
            category_value,
            "OK" if ok_category else "FALLO",
        )
        if not ok_category:
            return False

        ok_alarm = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
        )
        logger.debug(
            "[CATEGORY] Paso2 HR%s=%s -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            aid,
            "OK" if ok_alarm else "FALLO",
        )
        if not ok_alarm:
            return False

        await asyncio.sleep(INHIBIT_ALARM_ID_PULSE_MS / 1000.0)
        ok_alarm_reset = await self.modbus.write_holding_register_alarm(
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            0,
        )
        logger.debug(
            "[CATEGORY] Paso2b HR%s=0 (pulse reset %sms) -> %s",
            INHIBIT_FIXED_ALARM_ID_REGISTER,
            INHIBIT_ALARM_ID_PULSE_MS,
            "OK" if ok_alarm_reset else "FALLO",
        )
        if not ok_alarm_reset:
            return False

        self.alarm_category_cache[str(aid)] = category_value
        persisted = await self._persist_alarm_category(str(aid), category_value)
        logger.info(
            "[CATEGORY] Resultado final alarmId=%s category=%s plc=OK persist=%s",
            aid,
            category_value,
            "OK" if persisted else "FALLO",
        )
        return True

    def _get_alarm_runtime_config(self, alarm_id: str) -> Dict[str, Any]:
        """Devuelve config runtime consolidada para una alarma."""
        aid = str(alarm_id)
        cfg = self.alarms_config.get(aid, {}) if isinstance(self.alarms_config, dict) else {}
        delay = self.alarm_delay_cache.get(aid)
        if delay is None:
            delay = int(cfg.get("delay", 0) or 0)
        inhibit = self.alarm_inhibit_cache.get(aid)
        if inhibit is None:
            inhibit = int(cfg.get("inhibit", 0) or 0)
        invert = self.alarm_invert_cache.get(aid)
        if invert is None:
            invert = 1 if cfg.get("condition", 0) else 0
        category = self.alarm_category_cache.get(aid)
        if category not in (1, 2, 3):
            category = typeToCategory = (
                1 if str(cfg.get("type", "")).strip().lower() == "alarm"
                else 2 if str(cfg.get("type", "")).strip().lower() == "warning"
                else 3 if str(cfg.get("type", "")).strip().lower() == "caution"
                else 1
            )
            category = typeToCategory
        return {
            "alarmId": aid,
            "delay": int(delay),
            "inhibit": 1 if int(inhibit) else 0,
            "invert": 1 if int(invert) else 0,
            "category": int(category),
            "type": _category_to_type(int(category)),
            "alarm_config_version": int(self.alarm_config_version),
            "file": os.path.abspath(ALARMS_FILE),
        }

    def _get_alarm_runtime_snapshot(self) -> Dict[str, Any]:
        """Snapshot completo de configuración runtime para resincronización de clientes."""
        all_ids = {str(k) for k in self.alarms_config.keys()}
        all_ids.update(str(k) for k in self.alarm_inhibit_cache.keys())
        all_ids.update(str(k) for k in self.alarm_delay_cache.keys())
        all_ids.update(str(k) for k in self.alarm_category_cache.keys())
        inhibit = {}
        delay = {}
        category = {}
        for aid in sorted(all_ids, key=lambda x: int(x) if str(x).isdigit() else x):
            cfg = self._get_alarm_runtime_config(str(aid))
            inhibit[str(aid)] = int(cfg["inhibit"])
            delay[str(aid)] = int(cfg["delay"])
            category[str(aid)] = int(cfg["category"])
        return {
            "alarm_inhibit": inhibit,
            "alarm_delay": delay,
            "alarm_category": category,
            "alarm_config_version": int(self.alarm_config_version),
            "file": os.path.abspath(ALARMS_FILE),
        }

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
        if action == "getAlarmConfig":
            aid = command.get("alarmId") or command.get("alarm_id")
            if websocket:
                try:
                    if aid is None:
                        await websocket.send(json.dumps({
                            "type": "command_response",
                            "command": "alarmConfig",
                            "success": False,
                            "error": "missing_alarm_id",
                        }))
                    else:
                        payload = self._get_alarm_runtime_config(str(aid))
                        await websocket.send(json.dumps({
                            "type": "command_response",
                            "command": "alarmConfig",
                            "success": True,
                            **payload,
                        }))
                except Exception:
                    pass
            return
        if action == "getAlarmConfigSnapshot":
            if websocket:
                try:
                    payload = self._get_alarm_runtime_snapshot()
                    await websocket.send(json.dumps({
                        "type": "command_response",
                        "command": "alarmConfigSnapshot",
                        "success": True,
                        **payload,
                    }))
                except Exception:
                    pass
            return
        if action == "getAlarmConfigHealth":
            if websocket:
                try:
                    payload = self._get_alarm_config_health()
                    await websocket.send(json.dumps({
                        "type": "command_response",
                        "command": "alarmConfigHealth",
                        **payload,
                    }))
                except Exception:
                    pass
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

        # Escritura por signalId numérico: devices.json (20000–20068) → port 502; si no, signals.json (Output) → port 502
        sid_str = str(signal_id) if signal_id is not None else ""
        if sid_str.isdigit():
            # Device IDs 20000–20068: address/bit desde devices.json → holding bit port 502
            dev_cfg = (self.devices_config or {}).get(sid_str)
            if isinstance(dev_cfg, dict) and "address" in dev_cfg and "bit" in dev_cfg:
                addr = int(dev_cfg["address"])
                bit = int(dev_cfg["bit"])
                value = command.get("value", 0)
                mode = str(command.get("mode", "fixed")).lower()
                val_int = 1 if value and value not in (0, False, "0") else 0
                logger.info(
                    "[WRITE-PLC] deviceId=%s → address=%s bit=%s value=%s mode=%s (port 502, devices.json)",
                    sid_str, addr, bit, val_int, mode,
                )
                ok = await self.modbus.write_holding_bit(addr, bit, val_int)
                logger.info("[WRITE-PLC] Escritura Modbus port 502 (bit, device): %s", "OK" if ok else "FALLO")
                if ok and mode == "pulse" and val_int:
                    async def _pulse_device_bit_reset():
                        await asyncio.sleep(0.5)
                        await self.modbus.write_holding_bit(addr, bit, 0)
                    asyncio.create_task(_pulse_device_bit_reset())
                return

            cfg = self.signals_config.get(sid_str, {})
            if cfg.get("direction") != "Output":
                pass
            elif cfg.get("type") in ("digital", "bool", "boolean"):
                addr = cfg.get("address")
                bit = cfg.get("bit")
                if addr is not None and bit is not None:
                    value = command.get("value", 0)
                    mode = str(command.get("mode", "fixed")).lower()
                    val_int = 1 if value and value not in (0, False, "0") else 0
                    logger.info(
                        "[WRITE-PLC] signalId=%s → address=%s bit=%s value=%s mode=%s (port 502)",
                        sid_str, addr, bit, val_int, mode,
                    )
                    ok = await self.modbus.write_holding_bit(int(addr), int(bit), val_int)
                    logger.info("[WRITE-PLC] Escritura Modbus port 502 (bit): %s", "OK" if ok else "FALLO")
                    if ok and mode == "pulse" and val_int:
                        async def _pulse_plc_bit_reset():
                            await asyncio.sleep(0.5)
                            await self.modbus.write_holding_bit(int(addr), int(bit), 0)
                        asyncio.create_task(_pulse_plc_bit_reset())
            else:
                # Output analógico (o sin bit): escribir registro completo (ej. setpoint 0-100)
                addr = cfg.get("address")
                if addr is not None:
                    value = command.get("value", 0)
                    try:
                        val_int = int(float(value)) & 0xFFFF
                    except (TypeError, ValueError):
                        val_int = 0
                    logger.info(
                        "[WRITE-PLC] signalId=%s → address=%s value=%s (register, port 502)",
                        sid_str, addr, val_int,
                    )
                    ok = await self.modbus._write_register(int(addr), val_int)
                    logger.info("[WRITE-PLC] Escritura Modbus port 502 (register): %s", "OK" if ok else "FALLO")
            return

        if "alarmId" in command or "alarm_id" in command:
            aid = command.get("alarmId") or command.get("alarm_id")
            inhibit_value = command.get("inhibit")
            delay_value = (
                command.get("alarmDelay")
                if "alarmDelay" in command
                else command.get("alarm_delay")
                if "alarm_delay" in command
                else None
            )
            invert_value = command.get("alarmInvert") if "alarmInvert" in command else command.get("xInvert")
            category_value = command.get("alarmCategory") if "alarmCategory" in command else command.get("eCategory")
            if inhibit_value is None and delay_value is None and invert_value is None and category_value is None:
                inhibit_value = command.get("value", 0)
            if inhibit_value is not None:
                await self._write_inhibit(aid, int(inhibit_value))
            if delay_value is not None or category_value is not None:
                try:
                    await self._write_alarm_edit_config(
                        aid,
                        category_value=int(category_value) if category_value is not None else None,
                        delay_value=int(delay_value) if delay_value is not None else None,
                    )
                except Exception:
                    pass
            if invert_value is not None:
                inv_val = 1 if invert_value else 0
                await self._write_alarm_invert(aid, inv_val)
            return

        # Escritura por dirección Modbus (address, bit, value, mode, port). Puerto 503 = alarmas.
        # Con "bit" → escritura de bit; sin "bit" → escritura de holding completo (word).
        if "address" in command and "port" in command:
            addr = int(command.get("address", 0))
            val = int(command.get("value", 0))
            mode = str(command.get("mode", "fixed")).lower()
            port = int(command.get("port", MODBUS_PLC_PORT))
            if port == MODBUS_ALARM_PORT:
                if "bit" in command:
                    bit = int(command.get("bit", 0))
                    logger.info(
                        "[WRITE-Alarms] Comando recibido: port=503 address=%s bit=%s value=%s mode=%s",
                        addr, bit, val, mode,
                    )
                    ok = await self.modbus.write_holding_bit_alarm(addr, bit, 1 if val else 0)
                    logger.info("[WRITE-Alarms] Escritura Modbus port=503 (bit): %s", "OK" if ok else "FALLO")
                    if mode == "pulse" and val:
                        async def _pulse_alarm_bit_reset():
                            await asyncio.sleep(0.5)
                            await self.modbus.write_holding_bit_alarm(addr, bit, 0)
                        asyncio.create_task(_pulse_alarm_bit_reset())
                else:
                    logger.info(
                        "[WRITE-Alarms] Comando recibido: port=503 address=%s value=%s (holding word)",
                        addr, val,
                    )
                    ok = await self.modbus.write_holding_register_alarm(addr, val)
                    logger.info("[WRITE-Alarms] Escritura Modbus port=503 (register): %s", "OK" if ok else "FALLO")
            elif port == MODBUS_PLC_PORT and "bit" in command:
                bit = int(command.get("bit", 0))
                logger.info(
                    "[WRITE-PLC] Comando recibido: port=502 address=%s bit=%s value=%s mode=%s",
                    addr, bit, val, mode,
                )
                ok = await self.modbus.write_holding_bit(addr, bit, 1 if val else 0)
                logger.info("[WRITE-PLC] Escritura Modbus port 502 (bit): %s", "OK" if ok else "FALLO")
                if ok and mode == "pulse" and val:
                    async def _pulse_plc_bit_reset():
                        await asyncio.sleep(0.5)
                        await self.modbus.write_holding_bit(addr, bit, 0)
                    asyncio.create_task(_pulse_plc_bit_reset())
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
        last_non_empty_delta_ts = time.time()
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
                            "alarm_config_version": int(self.alarm_config_version),
                            "client_station": client_station,
                            "plc_status": {"connected": self.connection_status, "ip": getattr(self.modbus, "host", PLC_IP), "timestamp": time.time(), "primary_ip": PLC_PRIMARY_IP, "secondary_ip": PLC_BACKUP_IP or "", "is_switching": False},
                            "station_status": {"id": client_station, "has_watchdog": False, "watchdog_bit": None},
                        }))
                    except Exception:
                        pass
                    await asyncio.sleep(1.0)
                    continue

                send_all_digitals = cycle_count % DIGITAL_RESYNC_INTERVAL_CYCLES == 0
                send_all_alarms = cycle_count % ALARM_RESYNC_INTERVAL_CYCLES == 0
                if BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES > 0 and cycle_count % BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES == 0:
                    send_all_digitals = True
                    send_all_alarms = True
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

                # Anti-stall por cliente:
                # Si durante demasiado tiempo no hay deltas, forzar snapshot completo
                # para evitar pausas visibles en paneles (sensación de "congelado").
                has_delta = bool(
                    changed_signals
                    or changed_alarms
                    or changed_inhibit
                    or changed_delay
                    or changed_invert
                    or changed_category
                )
                now_ts = time.time()
                if has_delta:
                    last_non_empty_delta_ts = now_ts
                elif (now_ts - last_non_empty_delta_ts) >= BRIDGE_MAX_STALE_SEC:
                    changed_signals = {
                        sid: {**data, "timestamp": now_ts}
                        for sid, data in cache.items()
                    }
                    changed_alarms = alarms_snapshot.copy()
                    changed_inhibit = alarm_inhibit_snapshot.copy()
                    changed_delay = alarm_delay_snapshot.copy()
                    changed_invert = alarm_invert_snapshot.copy()
                    changed_category = alarm_category_snapshot.copy()
                    alarms_full = True
                    last_sent_signals = {sid: data.get("value") for sid, data in cache.items()}
                    last_sent_alarms = alarms_snapshot.copy()
                    last_sent_inhibit = alarm_inhibit_snapshot.copy()
                    last_sent_delay = alarm_delay_snapshot.copy()
                    last_sent_invert = alarm_invert_snapshot.copy()
                    last_sent_category = alarm_category_snapshot.copy()
                    last_non_empty_delta_ts = now_ts

                payload = {
                    "signals": changed_signals,
                    "alarms": changed_alarms,
                    "alarms_full": alarms_full,
                    "alarm_inhibit": changed_inhibit,
                    "alarm_delay": changed_delay,
                    "alarm_invert": changed_invert,
                    "alarm_category": changed_category,
                    "alarm_config_version": int(self.alarm_config_version),
                    "client_station": client_station,
                    "plc_status": {"connected": self.connection_status, "ip": getattr(self.modbus, "host", PLC_IP), "timestamp": time.time(), "primary_ip": PLC_PRIMARY_IP, "secondary_ip": PLC_BACKUP_IP or "", "is_switching": False},
                    "station_status": {"id": client_station, "has_watchdog": client_station in BRIDGE_STATION_CONFIG, "watchdog_bit": BRIDGE_STATION_CONFIG.get(client_station, {}).get("watchdog_index")},
                }
                payload_str = json.dumps(payload)
                await websocket.send(payload_str)
                elapsed = time.time() - cycle_start
                sleep_time = BRIDGE_WEBSOCKET_SEND_INTERVAL - elapsed
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
            except asyncio.CancelledError:
                break
            except websockets.exceptions.ConnectionClosed:
                break
            except Exception as e:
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

        send_task = asyncio.create_task(self.send_plc_data(websocket, station_id))
        try:
            async for message in websocket:
                try:
                    data = json.loads(message)
                    if isinstance(data, dict) and data.get("type") == "command":
                        await self._handle_command(data.get("data", {}), websocket=websocket)
                except json.JSONDecodeError:
                    pass
                except Exception:
                    pass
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

    async def start(self):
        """Inicia el bridge: conexión Modbus, loop de adquisición, WebSocket server."""
        self.running = True
        self._event_loop = asyncio.get_event_loop()
        ok = await self._create_client()
        if not ok:
            pass  # Reintentos en el loop
        else:
            self.bootstrap_done.set()

        self.acquisition_task = asyncio.create_task(self._acquisition_loop())
        self.watchdog_task = asyncio.create_task(self._watchdog_loop())

        async with websockets.serve(
            self.websocket_handler,
            "0.0.0.0",
            BRIDGE_WEBSOCKET_PORT,
            ping_interval=20,
            ping_timeout=10,
        ):
            await self._shutdown.wait()

    def stop(self):
        self.running = False
        self._shutdown.set()
        if self.acquisition_task:
            self.acquisition_task.cancel()
        if self.watchdog_task:
            self.watchdog_task.cancel()
        self._close_client()
