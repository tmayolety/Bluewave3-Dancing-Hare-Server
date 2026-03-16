#!/usr/bin/env python3
"""
Prueba de latencia Modbus TCP desde terminal.
pymodbus está en el venv del servicio, no en el Python del sistema.

Ejecutar en el Server (tras update_to_opt.sh):
  cd /opt/alarms-history && ./venv/bin/python3 test_modbus_latency.py

Desde el repo (sin venv en el repo): usar el venv de /opt:
  /opt/alarms-history/venv/bin/python3 test_modbus_latency.py
  (ejecutar desde la raíz del repo para que encuentre config.py, o desde /opt)

Usa PLC_IP, MODBUS_PLC_PORT, MODBUS_ALARM_PORT y MODBUS_SLAVE_ID de config.py.
"""
import asyncio
import os
import sys
import time

# Si se ejecuta desde repo, config está en cwd; si desde /opt, en /opt
if os.path.basename(os.getcwd()) != "alarms-history" and os.path.isdir("/opt/alarms-history"):
    sys.path.insert(0, "/opt/alarms-history")
    os.chdir("/opt/alarms-history")

try:
    from pymodbus.client import AsyncModbusTcpClient
except ImportError:
    print("pymodbus no está en este Python. Usa el venv del servicio:")
    print("  cd /opt/alarms-history && ./venv/bin/python3 test_modbus_latency.py")
    raise SystemExit(1)

from config import (
    PLC_IP,
    MODBUS_PLC_PORT,
    MODBUS_ALARM_PORT,
    MODBUS_SLAVE_ID,
    MODBUS_ALARM_BASE,
    MODBUS_ALARM_COUNT,
    MODBUS_MAX_CHUNK_SIZE,
)


async def main():
    print(f"PLC: {PLC_IP}")
    print(f"Puerto señales: {MODBUS_PLC_PORT}  Puerto alarmas: {MODBUS_ALARM_PORT}")
    print()

    # --- Conexión puerto señales (502) ---
    client = AsyncModbusTcpClient(PLC_IP, port=MODBUS_PLC_PORT)
    t0 = time.perf_counter()
    await client.connect()
    t_connect = (time.perf_counter() - t0) * 1000
    if not client.connected:
        print("❌ No se pudo conectar al puerto de señales.")
        return
    print(f"✅ Conexión señales: {t_connect:.0f} ms")

    # Lectura pequeña (ej. 10 registros desde 0)
    t0 = time.perf_counter()
    rr = await client.read_input_registers(address=0, count=10, slave=MODBUS_SLAVE_ID)
    t_small = (time.perf_counter() - t0) * 1000
    ok = not rr.isError() if rr else False
    print(f"   Lectura 10 regs (addr=0): {t_small:.0f} ms  {'OK' if ok else 'Error'}")

    # Lectura mediana (125 regs, un chunk típico)
    t0 = time.perf_counter()
    rr = await client.read_input_registers(address=0, count=125, slave=MODBUS_SLAVE_ID)
    t_med = (time.perf_counter() - t0) * 1000
    ok = not rr.isError() if rr else False
    print(f"   Lectura 125 regs (1 chunk): {t_med:.0f} ms  {'OK' if ok else 'Error'}")

    try:
        close_result = client.close()
        if asyncio.iscoroutine(close_result):
            await close_result
    except (TypeError, AttributeError):
        pass

    # --- Puerto alarmas (503) si es distinto ---
    if MODBUS_ALARM_PORT != MODBUS_PLC_PORT:
        alarm_client = AsyncModbusTcpClient(PLC_IP, port=MODBUS_ALARM_PORT)
        t0 = time.perf_counter()
        await alarm_client.connect()
        t_conn_al = (time.perf_counter() - t0) * 1000
        if alarm_client.connected:
            print(f"✅ Conexión alarmas (503): {t_conn_al:.0f} ms")
            t0 = time.perf_counter()
            rr = await alarm_client.read_input_registers(
                address=MODBUS_ALARM_BASE,
                count=min(125, MODBUS_ALARM_COUNT),
                slave=MODBUS_SLAVE_ID,
            )
            t_al = (time.perf_counter() - t0) * 1000
            ok = not rr.isError() if rr else False
            print(f"   Lectura alarmas (125 regs): {t_al:.0f} ms  {'OK' if ok else 'Error'}")
            try:
                close_result = alarm_client.close()
                if asyncio.iscoroutine(close_result):
                    await close_result
            except (TypeError, AttributeError):
                pass
        else:
            print("❌ No se pudo conectar al puerto de alarmas.")

    print()
    print("--- Resumen ---")
    if t_connect > 500:
        print(f"   ⚠️ Conexión lenta ({t_connect:.0f} ms). Revisar red/firewall.")
    if t_small > 200:
        print(f"   ⚠️ Lectura pequeña lenta ({t_small:.0f} ms). PLC o red.")
    if t_med > 500:
        print(f"   ⚠️ Lectura 125 regs lenta ({t_med:.0f} ms).")
    if t_connect < 100 and t_small < 100:
        print("   Red/PLC responden bien. Si las pantallas van lentas, revisar POLL_INTERVAL y BRIDGE_WEBSOCKET_SEND_INTERVAL en config.")


if __name__ == "__main__":
    asyncio.run(main())
