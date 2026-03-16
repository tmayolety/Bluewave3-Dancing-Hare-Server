# Fluidez de la HMI y arquitectura industrial

## Por qué la HMI puede ir “a tirones”

1. **Ciclo Modbus**  
   Una lectura completa (592 señales + 511 alarmas) tarda ~0,6–1 s según el PLC y la red. El ciclo del Server está limitado por ese tiempo: no se puede leer más rápido de lo que el PLC responde.

2. **Envío por WebSocket**  
   Por defecto el puente envía **solo lo que cambia** (deltas). Si en 0,15 s no ha cambiado nada, el mensaje lleva “señales=0” y el frontend no redibuja. La sensación de fluidez depende de recibir datos con frecuencia (aunque sean los mismos).

3. **Ajustes aplicados en este proyecto**  
   - **BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES=3**: cada ~0,45 s se envía un snapshot completo a los paneles.  
   - **BRIDGE_MAX_STALE_SEC=0,5**: si no hay cambios, se fuerza un snapshot completo cada 0,5 s.  
   - **DIGITAL/ALARM_RESYNC** cada 20 ciclos (~3 s) como respaldo.  

   Con esto la HMI debería sentirse más estable; si no, bajar a 2 ciclos o BRIDGE_MAX_STALE_SEC=0,4 (más tráfico).

---

## Alternativas para que fluya mejor

### 1. Ajuste fino en el Server (ya hecho + opcional)

- **BRIDGE_WEBSOCKET_SEND_INTERVAL=0,1** (o 0,05): envíos más frecuentes.  
- **BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES=2**: snapshot completo cada ~0,2–0,3 s.  
- **MODBUS_MAX_CHUNK_SIZE**: si el PLC lo permite, subir (p. ej. 250) reduce el número de peticiones por ciclo y puede bajar el tiempo de lectura (menos round-trips). Probar y medir con `test_modbus_latency.py`.

### 2. Acelerar el ciclo Modbus (PLC + red)

- **Menos chunks**: menos peticiones por ciclo (mismo MODBUS_MAX_CHUNK_SIZE o agrupar direcciones).  
- **MODBUS_TIMEOUT** algo más bajo si la red es estable (evita esperas largas en un solo chunk).  
- **Red dedicada** PLC–Server, sin tráfico pesado; comprobar que no haya pérdidas ni latencia alta (`ping`, `test_modbus_latency.py`).  
- En **WAGO**: revisar en el firmware si hay límites de conexiones Modbus TCP o de tasa de respuesta.

### 3. OPC UA en lugar de Modbus (si el PLC lo soporta)

- OPC UA permite **suscripciones**: el PLC notifica cambios y el cliente no tiene que hacer polling de todo el mapa cada 0,7 s.  
- Menor carga en el PLC y actualizaciones en tiempo real cuando algo cambia.  
- En Mirage se migró a Modbus por requisitos del proyecto; si en el futuro el PLC expone OPC UA y se puede usar, es la opción más “profesional” para muchos entornos industriales.

### 4. Arquitectura “como en industria”

- **Un servidor central (SCADA/HMI Server)** que habla con el PLC (Modbus, OPC UA, etc.) y varios clientes (paneles) que solo hablan con ese servidor es un patrón estándar.  
- Evita múltiples clientes pegados al PLC, centraliza lógica, historización y alarmas.  
- Lo que tienes (Server = puente Modbus + WebSocket, Display = cliente WS) encaja con ese modelo.

### 5. Límite práctico con Modbus TCP + polling

- Modbus TCP es **polling**: el servidor pregunta y el PLC responde. No hay “push” nativo.  
- Con ~600 señales y ~500 alarmas en varios chunks/segmentos, **0,5–1 s por ciclo** es habitual según PLC y red.  
- Para “sub-second” muy estable en todos los paneles haría falta menos datos por ciclo, OPC UA con suscripciones, o un protocolo propietario del fabricante.

---

## Congelación del Display 2–3 segundos

Si la HMI se **congela** 2–3 s de vez en cuando: (1) **PLC inundando**: si el PLC o una simulación cambia todas las señales/alarmas cada ciclo (p. ej. random), el Server envía mensajes enormes y el Display puede bloquearse. En logs del Server verás `Cache→WS: señales=592 alarmas=511` y un WARNING `Payload muy grande...`. Solución: en simulación no randomizar todo; en producción el Display ya aplica **parse diferido** y **aplicación por lotes** (60 señales / 80 alarmas por frame) para no congelar la UI.

---

## Conclusión

- La **arquitectura** (Server puente + Display por WebSocket) es sólida y alineada con prácticas industriales.  
- El “tirones” se debía sobre todo a **enviar solo deltas** y a que el snapshot completo llegaba poco a menudo; con **BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES** y **BRIDGE_MAX_STALE_SEC** más agresivos se mejora la fluidez sin cambiar de protocolo.  
- Las **congelaciones de 2–3 s** se mitigan con parse diferido y aplicación por lotes en el Display; si el PLC inunda, en logs aparece "Payload muy grande".
- El **límite de velocidad** lo marca el ciclo Modbus (~0,7 s); ver [DIAGNOSTICO-LENTITUD.md](DIAGNOSTICO-LENTITUD.md).
