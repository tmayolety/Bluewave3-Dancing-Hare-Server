# Puente OPC UA: rendimiento (Mirage, alineado con Display)

## Mejoras implementadas

El **Server (puente)** replica las optimizaciones del **Display**:

1. **Suscripciones OPC UA (datachange)**  
   El puente crea suscripciones a: **arrRealValues** (digital + analog en un solo array), **arrAlarmsStates**, **UI_arrInhibitInput**, e **iFbkActiveStation**. El PLC notifica los cambios y el puente actualiza la caché de inmediato; el polling solo se usa como fallback cuando no hay subscription o para eventos/bombas/config de alarmas.

2. **Conexión dedicada para escrituras (command_client)**  
   Las escrituras (comandos Mute/Ack/Reset, watchdog, globalvar) usan una segunda conexión OPC UA al PLC. No compiten con el `opcua_lock` de las lecturas, por lo que ack/reset y comandos responden al instante.

3. **Conexión dedicada para lectura rápida de alarmas (alarm_only_client)**  
   Opcional: lectura de arrAlarmsStates cada 100 ms sin usar opcua_lock, para que ack/reset se reflejen al instante aunque el ciclo de adquisición sea pesado.

4. **Intervalo entre lecturas**  
   **BRIDGE_OPCUA_MIN_INTERVAL** (por defecto 0.05 s) solo afecta a las lecturas por polling (fallback y ciclos de eventos/bombas/config).

5. **Historiador en executor**  
   El trabajo pesado de `process_alarm_update` (escritura en BD + actualización de cache) se ejecuta en un **executor** (thread) para no bloquear el event loop del puente. Así el WebSocket puede completar handshakes con los Display aunque el historiador tarde en procesar muchas alarmas.

## Variables de entorno útiles (Server)

| Variable | Por defecto | Descripción |
|---------|-------------|-------------|
| `POLL_INTERVAL` | 0.5 | Segundos entre ciclos (fallback y lecturas no suscritas). |
| `BRIDGE_OPCUA_MIN_INTERVAL` | 0.05 | Segundos mínimos entre dos lecturas OPC UA en polling. |
| `BRIDGE_WEBSOCKET_SEND_INTERVAL` | 0.1 | Segundos entre envíos al frontend (10 msg/s). |

## Logs del puente (diagnóstico de alarmas y lentitud)

Se usan prefijos para poder filtrar:

| Prefijo | Significado |
|--------|-------------|
| `[ALARM]` | Flujo de alarmas: datachange del PLC, process_snapshot, fast_read_loop, post-bootstrap. |
| `[ACQ]`  | Ciclo de adquisición: duración del ciclo, si hay subscription de alarmas, alarmas por polling. |
| `[WS]`   | Envío al Display: esperando primer ciclo, mensajes enviados. |
| `[PERF]` | **Rendimiento:** payload KB, tiempo json/send/total por ciclo; target 0,1 s. |

### Diagnóstico de velocidad (cuello de botella)

Para ver **solo logs de rendimiento**:

**Server:**
```bash
sudo journalctl -u alarms-history -f | grep "\[PERF\]"
```

Verás líneas como:
- `[PERF] WS ciclo N: alarms=X full=... | payload=Y KB | json=Zms send=Wms total=...s | target=0.10s`  
  - Si **total** se acerca o supera **target** (0,1 s), el envío no puede mantener 10 msg/s. Causas típicas: payload muy grande (muchas alarmas) o historian lento.

**Display (modo proxy):**
```bash
# Ver solo rendimiento en el proxy del Display
python ws_proxy.py 2>&1 | grep "\[PERF\]"
```

### Cuellos de botella conocidos y qué hacer

| Síntoma | Causa probable | Qué probar |
|--------|----------------|------------|
| `total` en [PERF] WS > 0,1 s | Payload grande (muchas alarmas) o historian lento | Reducir `ALARM_RESYNC_INTERVAL_CYCLES` (ej. 50) para enviar full menos veces; o optimizar historian (batch DB). |
| Ciclos [ACQ] muy largos (> 1 s) | Polling OPC UA pesado (terceros, bombas, config) | Asegurar que las suscripciones estén activas (arrRealValues, arrAlarmsStates, UI_arrInhibitInput); revisar `POLL_INTERVAL` y `BRIDGE_OPCUA_MIN_INTERVAL`. |
| Display recibe < 5 msg/s | Server no llega a 10 Hz | Revisar [PERF] en Server; reducir tamaño de payload o subir prioridad del proceso. |

Variables que afectan a la velocidad de envío:
- **BRIDGE_WEBSOCKET_SEND_INTERVAL**: 0,1 = 10 envíos/s por cliente. Si subes a 0,2, bajarás carga pero la HMI se actualizará más lento.
- **ALARM_RESYNC_INTERVAL_CYCLES**: cada N ciclos se envían **todas** las alarmas (payload grande). Por defecto 25. Subir a 50 reduce frecuencia de envíos full.

### Comandos para ver logs (Server)

**Si el Server corre como servicio (systemd):**

```bash
# Todo el log en tiempo real
sudo journalctl -u alarms-history -f

# Solo líneas de alarmas
sudo journalctl -u alarms-history -f | grep "\[ALARM\]"

# Solo ciclos de adquisición y tiempos
sudo journalctl -u alarms-history -f | grep "\[ACQ\]"

# Solo envíos WebSocket al Display
sudo journalctl -u alarms-history -f | grep "\[WS\]"

# Últimas 200 líneas (sin seguir)
sudo journalctl -u alarms-history -n 200 --no-pager
```

**Si el Server corre a mano (python):**

```bash
python start_server.py
python start_server.py 2>&1 | grep "\[ALARM\]"
```

## Diferencias con Maraya (PLC)

En **Mirage** el PLC usa un **array único arrRealValues** (digital + analog); no hay arrDigitalValues ni arrRawValues separados. El inhibit se lee y escribe en **UI_arrInhibitInput**. Los arrays de terceros son los 5 principales (consilium, navigation, asea, aventics, murphy). El path OPC UA por defecto es `Application.OPC_UA`.
