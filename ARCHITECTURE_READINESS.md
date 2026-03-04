# Comprobación de arquitectura: puente + Display (Mirage)

Lista de lo necesario para el cambio de arquitectura (Server = único cliente OPC UA, paneles Display leen del Server; 192.168.10.24 fallback a PLC directo).

## Server (puente)

### Lecturas (alineado con Display)
- [x] **arrRealValues** (digital + analog en un solo array) → signals_cache
- [x] **arrAlarmsStates** → alarms_cache
- [x] **UI_arrInhibitInput** → alarm_inhibit_cache (mismo array que escritura)
- [x] UI_arrAlarmsInputCfg (poll) → alarm_delay_cache, alarm_invert_cache, alarm_category_cache
- [x] iFbkActiveStation → engine_room_active / bridge_active en signals_cache
- [x] Bombas (GlobalFdDv udiTotalHours) → signals_cache
- [x] arrEvents → historiador (process_event_update)
- [x] Arrays de terceros (consilium, navigation, asea, aventics, murphy) → signals_cache

### Escrituras / comandos
- [x] openLimitEdit, closeLimitEdit, resetLimitError
- [x] openAlarmEdit, closeAlarmEdit
- [x] structure + field (bombas) con duración
- [x] alarmPb (Ack / Reset) por alarma
- [x] Estación activa (engine_room_active / bridge_active)
- [x] **signalLimits** (limitHH, limitH, limitL, limitLL) + command_response
- [x] **Inhibit** (UI_arrInhibitInput)
- [x] **Alarm delay** (tOnDelay en UI_arrAlarmsInputCfg + UI_xReqUpdateAlarmsCfg)
- [x] **Alarm invert** (xInvert) y **alarm category** (eCategory)
- [x] Escritura por signalId (globalvar) y pulse
- [x] Watchdog por estación (UI_arrSysWatchdog[watchdog_index]) según BRIDGE_STATIONS

### WebSocket
- [x] Mismo formato de mensaje que Display (signals, alarms, alarms_full, alarm_inhibit, alarm_delay, alarm_invert, alarm_category, plc_status, station_status)
- [x] Respuesta command_response para signalLimits

### Config / despliegue
- [x] USE_BRIDGE=1, BRIDGE_STATIONS, BRIDGE_WEBSOCKET_PORT
- [x] OPCUA_GLOBALVARS_BASE_PATH (Mirage: Application.OPC_UA por defecto)
- [x] install_ubuntu.sh, setup_ubuntu.sh, **update_to_opt.sh** (tras git pull), DEPLOYMENT.md, BRIDGE_PERFORMANCE.md

## Display (Mirage)

### Conexión al puente
- [x] BRIDGE_WS_URL por defecto (p. ej. ws://192.168.10.98:8765)
- [x] backend/ws_proxy.py: proxy localhost:8765 → puente
- [x] server.py __main__: si use_bridge() → run_proxy; si devuelve "direct" (fallback) → servidor OPC UA directo

### Fallback (192.168.10.24 — HMI M.S.B.)
- [x] FALLBACK_PANEL_IP = 192.168.10.24
- [x] Si el puente no está al arrancar → modo PLC directo
- [x] Si en modo proxy el puente se cae → lógica de recuperación / PLC directo en panel de fallback

### Documentación
- [x] ARCHITECTURE.md, README.md, bridge_config.py en Display

## Resumen

La arquitectura está alineada con el Display (array único arrRealValues, UI_arrInhibitInput, mismos comandos y formato WebSocket). Tras actualizar el Server con las mismas prácticas que Maraya (documentación, update_to_opt.sh, BRIDGE_PERFORMANCE, logs [ALARM]/[ACQ]/[WS]/[PERF]), el puente Mirage está listo para producción.
