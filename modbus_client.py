"""
Cliente Modbus TCP para el puente y el monitor.
Sustituye la conexión OPC UA: misma API lógica (señales, alarmas, inhibit, watchdog, comandos).
Basado en el patrón de bluewave3/backend (AsyncModbusTcpClient, chunks, read_input_registers).

Optimizaciones:
- Lectura de chunks de señales en secuencial (una petición tras otra): muchos PLCs procesan
  Modbus TCP una petición por vez por conexión; lanzar 21 en paralelo colapsaba la cola y
  causaba ~1 s de espera y fallos. Secuencial se comporta como QModMaster y suele ser más estable.
- Lectura del array de alarmas por segmentos en paralelo (puerto distinto).
- El puente (plc_bridge) lanza señales + alarmas + inhibit en paralelo cada ciclo.
"""
import asyncio
import logging
import struct
import time
from typing import Any, Dict, List, Optional, Tuple

from pymodbus.client import AsyncModbusTcpClient

from config import (
    PLC_IP,
    MODBUS_PLC_PORT,
    MODBUS_ALARM_PORT,
    MODBUS_SLAVE_ID,
    MODBUS_TIMEOUT,
    MODBUS_CONNECT_TIMEOUT,
    MODBUS_INPUT_BASE,
    MODBUS_ANALOG_BASE,
    MODBUS_ALARM_BASE,
    MODBUS_ALARM_COUNT,
    MODBUS_MAX_CHUNK_SIZE,
    MODBUS_SIGNAL_CHUNKS_CONCURRENCY,
    MODBUS_FLOAT_LITTLE_ENDIAN,
    MODBUS_HOLDING_INHIBIT_BASE,
    MODBUS_ALARM_HOLDING_MUTE,
    MODBUS_ALARM_HOLDING_TIMER_MS,
    MODBUS_HOLDING_WATCHDOG_BASE,
    MODBUS_HOLDING_PB_ALARMS_BASE,
)
from config import USE_SIGNAL_ID_AS_INDEX

logger = logging.getLogger(__name__)

def _normalize_signal_type(value: Optional[str]) -> Optional[str]:
    s = str(value or "").lower()
    if s in ("digital", "bool", "boolean"):
        return "digital"
    if s in ("analog", "analogue", "float", "real"):
        return "analog"
    return None


def _parse_scale(scale: Any) -> Optional[float]:
    """Convierte scale del JSON a float para dividir el raw. Acepta número, string '10'/'100', o 'x100'. Vacío/0 → None."""
    if scale is None:
        return None
    if isinstance(scale, (int, float)):
        return float(scale) if scale != 0 else None
    s = str(scale).strip()
    if not s:
        return None
    if s.startswith("x"):
        try:
            n = float(s[1:])
            return n if n != 0 else None
        except (ValueError, TypeError):
            return None
    try:
        n = float(s)
        return n if n != 0 else None
    except (ValueError, TypeError):
        return None


def combine_high_low_words_to_float(high_word: int, low_word: int, little_endian: Optional[bool] = None) -> float:
    """Combina dos palabras 16 bits en float IEEE-754. little_endian: True = como QModMaster 'Little' (por defecto en config)."""
    try:
        hi16 = int(high_word) & 0xFFFF
        lo16 = int(low_word) & 0xFFFF
        combined_u32 = ((hi16 << 16) | lo16) & 0xFFFFFFFF
        if little_endian if little_endian is not None else MODBUS_FLOAT_LITTLE_ENDIAN:
            return float(struct.unpack("<f", struct.pack("<I", combined_u32))[0])
        return float(struct.unpack(">f", struct.pack(">I", combined_u32))[0])
    except Exception:
        return 0.0


def build_signal_address_map(signals_config: dict) -> List[Dict[str, Any]]:
    """
    Construye la lista de señales con dirección Modbus.
    - Digitales: "address" + "bit" del JSON (o derivados de position/index).
    - Analógicas: "SW" del JSON = LSW (registro bajo); HSW = SW+1. Si no hay SW, se usa MODBUS_ANALOG_BASE + index*2.
    """
    entries = []
    for signal_id, cfg in (signals_config or {}).items():
        cfg = cfg or {}
        stype = _normalize_signal_type(cfg.get("type"))
        if not stype:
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
        limits = None
        if stype == "analog":
            limits = {
                "Min": cfg.get("min"),
                "Max": cfg.get("max"),
                "HH": cfg.get("HH"),
                "H": cfg.get("H"),
                "L": cfg.get("L"),
                "LL": cfg.get("LL"),
            }
        # Digitales: address + bit del JSON
        address = cfg.get("address")
        bit = cfg.get("bit")
        if stype == "digital" and address is not None:
            try:
                addr = int(address)
            except (ValueError, TypeError):
                addr = None
            if addr is not None:
                if bit is not None:
                    try:
                        bit = int(bit)
                    except (ValueError, TypeError):
                        bit = 0
                else:
                    bit = 0
                entries.append({
                    "id": str(signal_id),
                    "type": "digital",
                    "address": addr,
                    "bit": bit,
                    "description": desc,
                    "limits": None,
                    "analog_2regs": False,
                })
                continue
        # Analógicas con SW: LSW en SW, HSW en SW+1. Todas = float IEEE-754 (dos words → valor real, p. ej. 12.34 V).
        # - analog_1reg: un solo registro (entero) + opcional scale.
        sw = cfg.get("SW")
        if stype == "analog" and sw is not None:
            try:
                lsw = int(sw)
            except (ValueError, TypeError):
                lsw = None
            if lsw is not None:
                analog_1reg = bool(cfg.get("analog_1reg", False))
                scale = _parse_scale(cfg.get("scale"))
                entries.append({
                    "id": str(signal_id),
                    "type": "analog",
                    "address": lsw,
                    "bit": None,
                    "description": desc,
                    "limits": limits,
                    "analog_2regs": not analog_1reg,
                    "analog_1reg": analog_1reg,
                    "scale": scale,
                })
                continue
        # Analógicas con "address" (un solo registro), p. ej. thirdParties.json (sin SW)
        if stype == "analog" and address is not None:
            try:
                addr_int = int(address)
            except (ValueError, TypeError):
                addr_int = None
            if addr_int is not None:
                scale = _parse_scale(cfg.get("scale"))
                entries.append({
                    "id": str(signal_id),
                    "type": "analog",
                    "address": addr_int,
                    "bit": None,
                    "description": desc,
                    "limits": limits,
                    "analog_2regs": False,
                    "analog_1reg": True,
                    "scale": scale,
                })
                continue
        # Fallback: sin address (digital) ni SW (analog)
        if stype == "digital":
            reg = MODBUS_INPUT_BASE + index // 16
            b = index % 16
            entries.append({
                "id": str(signal_id),
                "type": "digital",
                "address": reg,
                "bit": b,
                "description": desc,
                "limits": None,
                "analog_2regs": False,
            })
        else:
            start_reg = MODBUS_ANALOG_BASE + index * 2
            entries.append({
                "id": str(signal_id),
                "type": "analog",
                "address": start_reg,
                "bit": None,
                "description": desc,
                "limits": limits,
                "analog_2regs": True,
            })
    return entries


def prepare_chunks(signal_entries: List[Dict], max_gap: int = 10, max_size: int = 125) -> List[Dict[str, int]]:
    """Agrupa direcciones en chunks consecutivos para lectura eficiente (como bluewave3)."""
    addresses = set()
    for e in signal_entries:
        addr = e["address"]
        addresses.add(addr)
        if e.get("analog_2regs") and e.get("type") == "analog":
            addresses.add(addr + 1)
    if not addresses:
        return []
    sorted_addrs = sorted(addresses)
    chunks = []
    current_start = sorted_addrs[0]
    current_end = sorted_addrs[0]
    for addr in sorted_addrs[1:]:
        gap = addr - current_end
        chunk_len = current_end - current_start + 1
        if gap <= max_gap and chunk_len + gap <= max_size:
            current_end = addr
        else:
            chunks.append({
                "start_address": current_start,
                "count": current_end - current_start + 1,
                "end_address": current_end,
            })
            current_start = addr
            current_end = addr
    chunks.append({
        "start_address": current_start,
        "count": current_end - current_start + 1,
        "end_address": current_end,
    })
    return chunks


class ModbusClient:
    """
    Cliente Modbus TCP: una conexión para señales (input/holding) y opcionalmente otra para alarmas (puerto distinto).
    """

    def __init__(
        self,
        host: str = PLC_IP,
        port: int = MODBUS_PLC_PORT,
        alarm_port: Optional[int] = None,
        slave_id: int = MODBUS_SLAVE_ID,
        timeout: float = MODBUS_TIMEOUT,
        signal_entries: Optional[List[Dict]] = None,
    ):
        self.host = host
        self.port = port
        self.alarm_port = alarm_port if alarm_port is not None else MODBUS_ALARM_PORT
        self.slave_id = slave_id
        self.timeout = timeout
        self.signal_entries = signal_entries or []
        self.chunks = prepare_chunks(self.signal_entries, max_size=MODBUS_MAX_CHUNK_SIZE)

        self.client: Optional[AsyncModbusTcpClient] = None
        self.alarm_client: Optional[AsyncModbusTcpClient] = None
        self.connection_status = False
        self.alarm_connection_status = False

    async def connect(self) -> bool:
        try:
            self.client = AsyncModbusTcpClient(self.host, port=self.port)
            await asyncio.wait_for(self.client.connect(), timeout=MODBUS_CONNECT_TIMEOUT)
            self.connection_status = self.client.connected
            if not self.connection_status:
                return False
            if self.alarm_port != self.port:
                self.alarm_client = AsyncModbusTcpClient(self.host, port=self.alarm_port)
                await asyncio.wait_for(self.alarm_client.connect(), timeout=MODBUS_CONNECT_TIMEOUT)
                self.alarm_connection_status = self.alarm_client.connected
            else:
                self.alarm_client = self.client
                self.alarm_connection_status = self.connection_status
            return self.connection_status
        except asyncio.TimeoutError:
            self.connection_status = False
            return False
        except Exception:
            self.connection_status = False
            return False

    async def disconnect(self):
        self.connection_status = False
        self.alarm_connection_status = False
        if self.alarm_client and self.alarm_client is not self.client:
            try:
                await self.alarm_client.close()
            except Exception:
                pass
            self.alarm_client = None
        if self.client:
            try:
                await self.client.close()
            except Exception:
                pass
            self.client = None

    def _register_map_from_chunks(self, chunk_results: List[Tuple[Dict, Optional[List[int]]]]) -> Dict[int, int]:
        reg_map = {}
        for chunk_info, registers in chunk_results:
            if registers is None:
                continue
            start = chunk_info["start_address"]
            for i, val in enumerate(registers):
                reg_map[start + i] = val
        return reg_map

    async def _read_one_chunk(self, ch: Dict) -> Tuple[Dict, Optional[List[int]]]:
        """Lee un chunk de input registers (para uso en paralelo con gather)."""
        try:
            rr = await asyncio.wait_for(
                self.client.read_input_registers(
                    address=ch["start_address"],
                    count=ch["count"],
                    slave=self.slave_id,
                ),
                timeout=self.timeout,
            )
            if rr.isError():
                return (ch, None)
            return (ch, rr.registers)
        except asyncio.TimeoutError:
            return (ch, None)
        except Exception:
            return (ch, None)

    async def read_input_chunks(self) -> Optional[Dict[int, int]]:
        """Lee los chunks con concurrencia limitada (por defecto 1 = secuencial). Evita saturar
        la cola del PLC; 21 en paralelo causaba timeouts. Con 1 se comporta como QModMaster.
        MODBUS_SIGNAL_CHUNKS_CONCURRENCY=2 o 3 acelera un poco si el PLC lo tolera."""
        if not self.client or not self.client.connected:
            return None
        concurrency = MODBUS_SIGNAL_CHUNKS_CONCURRENCY
        if concurrency == 1:
            normalized = []
            for ch in self.chunks:
                try:
                    r = await self._read_one_chunk(ch)
                    normalized.append(r)
                except Exception:
                    normalized.append((ch, None))
            return self._register_map_from_chunks(normalized)
        # Lectura por tandas de hasta `concurrency` chunks en paralelo
        normalized = []
        for i in range(0, len(self.chunks), concurrency):
            batch = self.chunks[i : i + concurrency]
            tasks = [self._read_one_chunk(ch) for ch in batch]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for j, r in enumerate(results):
                if isinstance(r, Exception):
                    normalized.append((batch[j], None))
                else:
                    normalized.append(r)
        return self._register_map_from_chunks(normalized)

    async def read_signals(self, register_map: Optional[Dict[int, int]] = None) -> Dict[str, Dict[str, Any]]:
        """Devuelve el mismo formato que plc_bridge._read_real_values_array: signal_id -> {value, type, description, timestamp}."""
        out = {}
        if register_map is None:
            register_map = await self.read_input_chunks()
        if not register_map:
            return out
        ts = time.time()
        for entry in self.signal_entries:
            sid = entry["id"]
            addr = entry["address"]
            stype = entry["type"]
            desc = entry.get("description", sid)
            if stype == "digital":
                reg_val = register_map.get(addr, 0)
                bit = entry.get("bit", 0)
                val = 1 if (reg_val & (1 << bit)) else 0
                out[sid] = {"value": val, "type": "digital", "description": desc, "timestamp": ts}
            else:
                if entry.get("analog_2regs"):
                    # Todas las analógicas (2 regs): float IEEE-754. LSW=addr, HSW=addr+1.
                    low = register_map.get(addr, 0)
                    high = register_map.get(addr + 1, 0)
                    val = combine_high_low_words_to_float(high, low)
                elif entry.get("analog_1reg"):
                    raw = register_map.get(addr, 0)
                    scale = entry.get("scale")
                    # scale: dividir por el valor; si no hay o es 0, no hacer nada
                    val = (float(raw) / scale) if (scale is not None and scale != 0) else float(raw)
                else:
                    val = float(register_map.get(addr, 0))
                item = {"value": val, "type": "analog", "description": desc, "timestamp": ts}
                if entry.get("limits"):
                    item["limits"] = entry["limits"]
                out[sid] = item
        return out

    async def _read_alarm_segment(self, client, offset: int, count: int) -> Tuple[int, Optional[List[int]]]:
        """Lee un segmento del array de alarmas (para paralelizar con gather)."""
        try:
            rr = await asyncio.wait_for(
                client.read_input_registers(
                    address=MODBUS_ALARM_BASE + offset,
                    count=count,
                    slave=self.slave_id,
                ),
                timeout=self.timeout,
            )
            if rr.isError():
                return (offset, None)
            return (offset, rr.registers)
        except Exception:
            return (offset, None)

    async def read_alarm_array(self) -> Dict[str, int]:
        """Lee registros de alarmas en paralelo por segmentos.

        La clave de salida usa la direccion Modbus real (base + offset + indice).
        Asi evitamos desfases cuando el PLC expone una palabra de estado en 0 y las
        alarmas catalogadas empiezan en 1.
        Incluye input 1000 (estado), 1001 (timer ms) y 1002 (transfer On Duty) puerto 503 como HR1000/HR1001/HR1002.
        """
        client = self.alarm_client if self.alarm_client else self.client
        if not client or not client.connected:
            return {}
        out = {}
        max_per = MODBUS_MAX_CHUNK_SIZE
        segments = [
            (offset, min(max_per, MODBUS_ALARM_COUNT - offset))
            for offset in range(0, MODBUS_ALARM_COUNT, max_per)
        ]
        if not segments:
            return out
        tasks = [self._read_alarm_segment(client, off, cnt) for off, cnt in segments]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        try:
            for r in results:
                if isinstance(r, Exception):
                    continue
                offset, registers = r
                if registers is None:
                    continue
                for i, val in enumerate(registers):
                    aid = str(MODBUS_ALARM_BASE + offset + i)
                    out[aid] = int(val) if val is not None else 0
        except Exception:
            pass
        # Input 1000, 1001, 1002 puerto 503 (estado, timer Unattended, transfer On Duty)
        regs = await self._read_input_registers_alarm(MODBUS_ALARM_HOLDING_MUTE, 3)
        if regs is not None and len(regs) >= 2:
            out["HR1000"] = int(regs[0])
            out["HR1001"] = int(regs[1])
        if regs is not None and len(regs) >= 3:
            out["HR1002"] = int(regs[2])  # 2 = solicitud transfer On Duty para EAS1
        return out

    async def read_inhibit_array(self, count: int = 512) -> Dict[str, Any]:
        """Lee holding registers de inhibit (índice 0-based -> alarm_id 1-based)."""
        if not self.client or not self.client.connected:
            return {}
        out = {}
        try:
            rr = await asyncio.wait_for(
                self.client.read_holding_registers(
                    address=MODBUS_HOLDING_INHIBIT_BASE,
                    count=min(count, MODBUS_MAX_CHUNK_SIZE * 4),
                    slave=self.slave_id,
                ),
                timeout=self.timeout,
            )
            if rr.isError():
                return {}
            for i, val in enumerate(rr.registers):
                out[str(i + 1)] = 1 if val else 0
        except Exception:
            pass
        return out

    async def write_inhibit(self, alarm_id: str, value: int) -> bool:
        try:
            index = int(alarm_id)
            if index < 1:
                return False
        except (ValueError, TypeError):
            return False
        addr = MODBUS_HOLDING_INHIBIT_BASE + (index - 1)
        return await self._write_register(addr, 1 if value else 0)

    async def write_watchdog(self, index_0based: int, value: bool) -> bool:
        """index_0based: 0=15001, 1=15002, 2=Server, 3+=paneles."""
        addr = MODBUS_HOLDING_WATCHDOG_BASE + index_0based
        return await self._write_register(addr, 1 if value else 0)

    async def write_alarm_pb(self, alarm_id: str, _field_name: str = "xAck") -> bool:
        """Pulso de pushbutton para ack/reset (una dirección por alarma, bit o registro)."""
        try:
            index = int(alarm_id)
            if index < 1:
                return False
        except (ValueError, TypeError):
            return False
        addr = MODBUS_HOLDING_PB_ALARMS_BASE + (index - 1)
        wr = await self._write_register(addr, 1)
        if wr:
            await asyncio.sleep(0.05)
            await self._write_register(addr, 0)
        return wr

    async def _write_register(self, address: int, value: int) -> bool:
        if not self.client or not self.client.connected:
            return False
        try:
            wr = await asyncio.wait_for(
                self.client.write_register(address=address, value=value, slave=self.slave_id),
                timeout=self.timeout,
            )
            return not wr.isError()
        except Exception:
            return False

    async def read_holding_registers(self, address: int, count: int) -> Optional[List[int]]:
        if not self.client or not self.client.connected:
            return None
        try:
            rr = await asyncio.wait_for(
                self.client.read_holding_registers(address=address, count=count, slave=self.slave_id),
                timeout=self.timeout,
            )
            return rr.registers if not rr.isError() else None
        except Exception:
            return None

    async def write_holding_bit(self, address: int, bit: int, value: int) -> bool:
        regs = await self.read_holding_registers(address, 1)
        if regs is None:
            return False
        current = regs[0]
        new_val = (current | (1 << bit)) if value else (current & ~(1 << bit))
        return await self._write_register(address, new_val)

    async def _read_input_registers_alarm(self, address: int, count: int) -> Optional[List[int]]:
        """Lee input registers en el puerto de alarmas (503). Ej.: 1000 (estado), 1001 (timer ms)."""
        if not self.alarm_client or not self.alarm_client.connected:
            return None
        try:
            rr = await asyncio.wait_for(
                self.alarm_client.read_input_registers(
                    address=address, count=count, slave=self.slave_id
                ),
                timeout=self.timeout,
            )
            return rr.registers if not rr.isError() else None
        except Exception:
            return None

    async def _read_holding_registers_alarm(self, address: int, count: int) -> Optional[List[int]]:
        """Lee holding registers en el puerto de alarmas (503)."""
        if not self.alarm_client or not self.alarm_client.connected:
            return None
        try:
            rr = await asyncio.wait_for(
                self.alarm_client.read_holding_registers(
                    address=address, count=count, slave=self.slave_id
                ),
                timeout=self.timeout,
            )
            return rr.registers if not rr.isError() else None
        except Exception:
            return None

    async def _write_register_alarm(self, address: int, value: int) -> bool:
        """Escribe un holding register en el puerto de alarmas (503)."""
        if not self.alarm_client or not self.alarm_client.connected:
            return False
        try:
            wr = await asyncio.wait_for(
                self.alarm_client.write_register(
                    address=address, value=value, slave=self.slave_id
                ),
                timeout=self.timeout,
            )
            return not wr.isError()
        except Exception:
            return False

    async def write_holding_bit_alarm(self, address: int, bit: int, value: int) -> bool:
        """Escribe un bit en un holding register del puerto de alarmas (503). Dirección 0 bit 0 = Mute All."""
        regs = await self._read_holding_registers_alarm(address, 1)
        if regs is None:
            return False
        current = regs[0]
        new_val = (current | (1 << bit)) if value else (current & ~(1 << bit))
        return await self._write_register_alarm(address, new_val)

    async def write_holding_register_alarm(self, address: int, value: int) -> bool:
        """Escribe un holding register completo en el puerto de alarmas (503)."""
        try:
            reg_address = int(address)
            reg_value = int(value) & 0xFFFF
        except (ValueError, TypeError):
            return False
        return await self._write_register_alarm(reg_address, reg_value)
