# Diagnóstico: datos lentos en las pantallas

Si los datos del PLC llegan con mucho retraso a los paneles, comprobar en este orden.

## 1. Probar Modbus desde terminal (¿es el PLC o nuestra app?)

En el **Server** (o en un equipo con acceso al PLC y Python):

```bash
cd /home/mirage/Bluewave3-Mirage-Server
python3 test_modbus_latency.py
```

Si el código está en `/opt/alarms-history` (tras `update_to_opt.sh`):

```bash
cd /opt/alarms-history && ./venv/bin/python3 test_modbus_latency.py
```

- **Conexión > 500 ms** o **lectura > 200 ms**: problema de red o PLC (firewall, latencia, PLC sobrecargado).
- **Conexión y lectura < 100 ms**: el PLC responde bien; el cuello de botella está en nuestro ciclo (polling o envío WebSocket).

Ajustar IP/puertos si el test se ejecuta en otro equipo: `PLC_IP=192.168.10.123 MODBUS_ALARM_PORT=503 python3 test_modbus_latency.py`.

## 2. Revisar logs del bridge en el Server

```bash
journalctl -u alarms-history -f
# o: journalctl -u bluewave-backend.service -f
```

**Qué mirar (si los datos llegan con ~20 s de retraso):**

- **`[ACQ] ciclo N: X.XXXs total (lectura=Y.YYs)`**:  
  - Si **total** es ~20 s: el ciclo entero tarda 20 s (alguna lectura o tarea posterior bloquea).  
  - Si **lectura** es > 1 s: la lectura Modbus está tardando (timeout por defecto 1 s por petición; si el PLC no responde, el ciclo puede acercarse a 1 s).  
  - Si total ~0,5 s y lectura ~0,3 s: el ciclo va bien; el retraso no está en el bridge.

- **`Modbus read_input error chunk 501`**: un chunk (dirección 501) devuelve error del PLC; no suele añadir latencia (el PLC responde con error). Si el PLC no expone esa zona, es esperado; el resto de señales se actualizan igual.

- **`[ACQ] ⚠️ Sin conexión PLC. Reconectando en X.Xs`**: si sale a menudo, el bridge pierde la conexión Modbus (red, PLC, firewall) y puede haber lapsos de muchos segundos entre actualizaciones.

- **`[WS] send_plc_data: caché de señales vacía`**: el bridge no está recibiendo señales del PLC; los paneles reciben payload vacío.

- **`[PERF] WS ciclo`**: tiempo de envío por WebSocket; si es alto, el JSON es muy grande o el envío es lento.

## 3. Intervalos de configuración (Server)

En `config.py` o variables de entorno:

| Variable | Por defecto | Efecto si es alto |
|----------|-------------|--------------------|
| **POLL_INTERVAL** | 0,5 s | Cuanto mayor, más tiempo puede tardar un cambio del PLC en leerse. Probar 0,25 o 0,3. |
| **BRIDGE_WEBSOCKET_SEND_INTERVAL** | 0,1 s | Cuanto mayor, más retraso entre “tenemos datos en caché” y “los enviamos al panel”. Probar 0,05. |

Para probar sin tocar código:

```bash
export POLL_INTERVAL=0.25
export BRIDGE_WEBSOCKET_SEND_INTERVAL=0.05
# reiniciar el servicio del bridge
```

## 4. Panel (Display)

- Si el panel va en **modo puente** (proxy al Server), la lentitud suele estar en el Server (pasos 1–3).
- Si el panel va en **modo directo** (Modbus directo al PLC), en el panel revisar `POLL_INTERVAL` y `WEBSOCKET_SEND_INTERVAL` en su `config.py` y ejecutar allí también `test_modbus_latency.py` (copiando el script y usando su config) para medir latencia Modbus en el panel.

## 5. Retraso de ~20 segundos (cambio en PLC tarda 20 s en verse)

No es normal; suele ser uno de estos casos:

1. **Ciclo de adquisición muy lento**  
   En logs: `[ACQ] ciclo N: 20.XXXs total` o `lectura=18.00s`.  
   → La lectura Modbus (o algo después) tarda ~20 s. Posibles causas: muchos timeouts (chunks que fallan), PLC que serializa peticiones y tarda 1–2 s por petición, o una tarea bloqueante en el loop.  
   → Revisar también si aparece `[ACQ] ciclo X: lectura Modbus (señales+alarmas+inhib) tardó X.XXs` con valores altos.

2. **Reconexiones constantes**  
   En logs: `[ACQ] ⚠️ Sin conexión PLC. Reconectando en 5.0s (intento N)`.  
   → Si esto se repite, el bridge pierde la conexión; entre reconexiones los paneles no reciben datos nuevos. Revisar red, firewall, que el PLC no cierre la conexión.

3. **Caché vacía**  
   En logs: `[WS] send_plc_data: caché de señales vacía`.  
   → El acquisition_loop no está rellenando `signals_cache` (lectura falla o devuelve vacío). Los paneles reciben `signals: {}` hasta que llegue la primera lectura buena.

4. **Panel en modo directo y backend Display lento**  
   Si el panel no usa el puente y habla Modbus directo al PLC, el retraso puede estar en el backend Display (mismo tipo de comprobaciones: logs de ciclo, caché vacía, reconexiones).

**Timeouts Modbus (evitar picos de 3 s):** Por defecto `MODBUS_TIMEOUT=1.0` (timeout por petición) y `MODBUS_CONNECT_TIMEOUT=2.0` (timeout al conectar). Si el PLC no responde, el ciclo espera como máximo 1 s en lugar de 3 s. Para red muy lenta: `MODBUS_TIMEOUT=2` o `3`.

## 6. HMI va a tirones (actualizaciones cada ~1 s en lugar de fluidas)

**Causa:** El puente envía sobre todo **deltas** (solo lo que cambia). Si casi nada cambia entre envíos, los paneles reciben "señales=0 alarmas=0" y la pantalla no se redibuja hasta que toca un snapshot completo (por defecto cada BRIDGE_MAX_STALE_SEC o cada resync).

**Ajustes en el Server** (config o `/etc/alarms-history.env`):

| Variable | Por defecto (nuevo) | Efecto |
|----------|---------------------|--------|
| **BRIDGE_MAX_STALE_SEC** | 0,5 | Si no hay cambios, forzar snapshot completo cada N segundos. Más bajo = más fluido, más tráfico. |
| **BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES** | 3 | Enviar snapshot completo cada N ciclos de envío WS (cada 3×0,15 s ≈ 0,45 s). 0 = desactivado. |
| **DIGITAL_RESYNC_INTERVAL_CYCLES** / **ALARM_RESYNC_INTERVAL_CYCLES** | 20 | Cada N ciclos de envío se envían todas las señales/alarmas. 20 ≈ cada 3 s. |

Para máxima fluidez (más tráfico):

```bash
BRIDGE_WEBSOCKET_SEND_INTERVAL=0.1
BRIDGE_MAX_STALE_SEC=0.4
BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES=2
```

Reiniciar: `sudo systemctl restart alarms-history`.

## 7. Resumen rápido

1. **`python3 test_modbus_latency.py`** (con venv de /opt) → ¿PLC/red rápidos?
2. **Logs `[ACQ] ciclo`** → ¿total o lectura > 1 s? ¿Reconexiones?
3. **Logs `[WS] caché vacía`** → ¿El bridge tiene datos para enviar?
4. Si el ciclo va bien pero la pantalla va lenta → bajar POLL_INTERVAL / BRIDGE_WEBSOCKET_SEND_INTERVAL puede ayudar; si el ciclo ya tarda 20 s, hay que corregir eso antes.
5. Si la HMI va **a tirones** → subir frecuencia de snapshot completo (BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES=2 o 3, BRIDGE_MAX_STALE_SEC=0,4–0,5).
