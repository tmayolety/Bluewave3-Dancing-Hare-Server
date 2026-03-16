"""
Módulo de base de datos para el servidor de datos históricos.
Maneja la creación de tablas y operaciones de base de datos.
"""
import sqlite3
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from contextlib import contextmanager

logger = logging.getLogger(__name__)

# Estados de alarma según el código del AMS
ALARM_STATE_NO_ACTIVE = 0
ALARM_STATE_ACTIVE = 1
ALARM_STATE_ACKNOWLEDGED = 2
ALARM_STATE_RESET = 3
ALARM_STATE_ACKNOWLEDGED_RESET = 4

class Database:
    def __init__(self, db_path: str = "alarms_history.db"):
        """
        Inicializa la conexión a la base de datos.
        
        Args:
            db_path: Ruta al archivo de base de datos SQLite
        """
        self.db_path = db_path
        self._init_database()
    
    def _init_database(self):
        """Inicializa las tablas de la base de datos si no existen"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Tabla de alarmas (catálogo de alarmas)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS alarms_catalog (
                    alarm_id TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    group_name TEXT,
                    type TEXT,
                    signal_id TEXT,
                    operator TEXT,
                    condition_value TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Tabla de histórico de cambios de estado de alarmas
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS alarms_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alarm_id TEXT NOT NULL,
                    state INTEGER NOT NULL,
                    previous_state INTEGER,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (alarm_id) REFERENCES alarms_catalog(alarm_id)
                )
            """)
            
            # Índices para mejorar el rendimiento de consultas
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_alarms_history_alarm_id 
                ON alarms_history(alarm_id)
            """)
            
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_alarms_history_timestamp 
                ON alarms_history(timestamp DESC)
            """)
            
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_alarms_history_state 
                ON alarms_history(state)
            """)

            # Tabla de eventos (catálogo de eventos)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS events_catalog (
                    event_id TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    group_name TEXT,
                    signal_id TEXT,
                    operator TEXT,
                    condition_value TEXT,
                    delay TEXT,
                    number_array TEXT,
                    position TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Tabla de histórico de eventos
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS events_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (event_id) REFERENCES events_catalog(event_id)
                )
            """)

            # Índices para eventos
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_history_event_id
                ON events_history(event_id)
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_history_timestamp
                ON events_history(timestamp DESC)
            """)

            # Tabla de señales (catálogo de señales)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS signals_catalog (
                    signal_id TEXT PRIMARY KEY,
                    signal_name TEXT,
                    description TEXT,
                    group_name TEXT,
                    unit TEXT,
                    direction TEXT,
                    signal_type TEXT,
                    number_array INTEGER,
                    position INTEGER,
                    min REAL,
                    max REAL,
                    hh REAL,
                    h REAL,
                    l REAL,
                    ll REAL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Tabla de histórico de valores analógicos
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS analog_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id TEXT NOT NULL,
                    value REAL,
                    raw_value REAL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (signal_id) REFERENCES signals_catalog(signal_id)
                )
            """)

            # Índices para señales analógicas
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_analog_history_signal_id
                ON analog_history(signal_id)
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_analog_history_timestamp
                ON analog_history(timestamp DESC)
            """)
            
            conn.commit()
            logger.info("✅ Base de datos inicializada correctamente")
    
    @contextmanager
    def _get_connection(self):
        """Context manager para obtener conexiones a la base de datos"""
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row  # Permite acceso por nombre de columna
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass
        try:
            yield conn
        finally:
            conn.close()
    
    def insert_alarm_catalog(self, alarm_id: str, description: str, 
                            group_name: str = None, type: str = None,
                            signal_id: str = None, operator: str = None,
                            condition_value: str = None) -> bool:
        """
        Inserta o actualiza una alarma en el catálogo.
        
        Returns:
            True si se insertó/actualizó correctamente
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO alarms_catalog 
                    (alarm_id, description, group_name, type, signal_id, operator, condition_value, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (alarm_id, description, group_name, type, signal_id, operator, condition_value))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando alarma en catálogo {alarm_id}: {e}")
            return False

    def insert_event_catalog(self, event_id: str, description: str,
                             group_name: str = None, signal_id: str = None,
                             operator: str = None, condition_value: str = None,
                             delay: str = None, number_array: str = None,
                             position: str = None) -> bool:
        """
        Inserta o actualiza un evento en el catálogo.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO events_catalog
                    (event_id, description, group_name, signal_id, operator, condition_value, delay, number_array, position, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (
                    event_id, description, group_name, signal_id, operator,
                    condition_value, delay, number_array, position
                ))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando evento en catálogo {event_id}: {e}")
            return False
    
    def get_alarm_last_state(self, alarm_id: str) -> Optional[int]:
        """
        Obtiene el último estado registrado de una alarma.
        
        Returns:
            Estado de la alarma (0-4) o None si no hay registros
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT state FROM alarms_history
                    WHERE alarm_id = ?
                    ORDER BY timestamp DESC
                    LIMIT 1
                """, (alarm_id,))
                row = cursor.fetchone()
                return row[0] if row else None
        except Exception as e:
            logger.error(f"❌ Error obteniendo último estado de alarma {alarm_id}: {e}")
            return None

    def get_alarm_last_states_batch(self, alarm_ids: List[str]) -> Dict[str, int]:
        """
        Obtiene el último estado de varias alarmas en una sola consulta.
        Returns:
            Dict alarm_id -> state (solo para alarmas que tienen al menos un registro).
        """
        if not alarm_ids:
            return {}
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                placeholders = ",".join("?" * len(alarm_ids))
                # Último registro por alarm_id (compatible con SQLite sin window functions)
                cursor.execute(f"""
                    SELECT h1.alarm_id, h1.state
                    FROM alarms_history h1
                    INNER JOIN (
                        SELECT alarm_id, MAX(timestamp) AS ts
                        FROM alarms_history
                        WHERE alarm_id IN ({placeholders})
                        GROUP BY alarm_id
                    ) last ON h1.alarm_id = last.alarm_id AND h1.timestamp = last.ts
                """, alarm_ids)
                return {row[0]: row[1] for row in cursor.fetchall()}
        except Exception as e:
            logger.error(f"❌ Error obteniendo últimos estados (batch): {e}")
            return {}

    def insert_alarm_state_changes_batch(
        self, changes: List[Tuple[str, int, Optional[int]]]
    ) -> int:
        """
        Inserta muchos cambios de estado en una sola transacción.
        changes: lista de (alarm_id, state, previous_state).
        Returns:
            Número de filas insertadas.
        """
        if not changes:
            return 0
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.executemany("""
                    INSERT INTO alarms_history (alarm_id, state, previous_state, timestamp)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                """, [(a, s, p) for a, s, p in changes])
                conn.commit()
                return len(changes)
        except Exception as e:
            logger.error(f"❌ Error insertando cambios de estado (batch): {e}")
            return 0

    def insert_signal_catalog(self, signal_id: str, signal_name: str = None,
                              description: str = None, group_name: str = None,
                              unit: str = None, direction: str = None,
                              signal_type: str = None, number_array: int = None,
                              position: int = None, min_value: float = None,
                              max_value: float = None, hh: float = None,
                              h: float = None, l: float = None, ll: float = None) -> bool:
        """
        Inserta o actualiza una señal en el catálogo de señales.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT OR REPLACE INTO signals_catalog
                    (signal_id, signal_name, description, group_name, unit, direction, signal_type,
                     number_array, position, min, max, hh, h, l, ll, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (
                    signal_id,
                    signal_name,
                    description,
                    group_name,
                    unit,
                    direction,
                    signal_type,
                    number_array,
                    position,
                    min_value,
                    max_value,
                    hh,
                    h,
                    l,
                    ll
                ))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando señal en catálogo {signal_id}: {e}")
            return False

    def insert_analog_history(self, signal_id: str, value: float,
                              raw_value: Optional[float] = None) -> bool:
        """
        Inserta un valor analógico en el histórico.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO analog_history (signal_id, value, raw_value, timestamp)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                """, (signal_id, value, raw_value))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando histórico analógico {signal_id}: {e}")
            return False

    def insert_event_occurrence(self, event_id: str) -> bool:
        """
        Inserta una ocurrencia de evento en el histórico.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO events_history (event_id, timestamp)
                    VALUES (?, CURRENT_TIMESTAMP)
                """, (event_id,))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando evento {event_id}: {e}")
            return False

    def get_analog_history(self, signal_id: Optional[Any] = None, limit: int = 100,
                           offset: int = 0, start_date: datetime = None,
                           end_date: datetime = None, sample_minutes: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Obtiene el histórico de valores analógicos.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                query = ""
                params = []

                filters = []
                if signal_id:
                    if isinstance(signal_id, (list, tuple)):
                        placeholders = ",".join(["?"] * len(signal_id))
                        filters.append(f"h.signal_id IN ({placeholders})")
                        params.extend(signal_id)
                    else:
                        filters.append("h.signal_id = ?")
                        params.append(signal_id)

                if start_date:
                    filters.append("h.timestamp >= ?")
                    if isinstance(start_date, datetime):
                        params.append(start_date.strftime("%Y-%m-%d %H:%M:%S"))
                    else:
                        params.append(start_date)

                if end_date:
                    filters.append("h.timestamp <= ?")
                    if isinstance(end_date, datetime):
                        params.append(end_date.strftime("%Y-%m-%d %H:%M:%S"))
                    else:
                        params.append(end_date)

                where_clause = " AND ".join(filters)
                if where_clause:
                    where_clause = f"WHERE {where_clause}"

                if sample_minutes:
                    sample_seconds = int(sample_minutes * 60)
                    query = f"""
                        WITH bucketed AS (
                            SELECT
                                h.signal_id,
                                CAST(strftime('%s', h.timestamp) / ? AS INTEGER) AS bucket,
                                MAX(h.timestamp) AS max_ts
                            FROM analog_history h
                            {where_clause}
                            GROUP BY h.signal_id, bucket
                        )
                        SELECT
                            h.id,
                            h.signal_id,
                            c.signal_name,
                            c.description,
                            c.group_name,
                            c.unit,
                            h.value,
                            h.raw_value,
                            h.timestamp
                        FROM analog_history h
                        JOIN bucketed b
                          ON h.signal_id = b.signal_id
                         AND h.timestamp = b.max_ts
                        LEFT JOIN signals_catalog c ON h.signal_id = c.signal_id
                        ORDER BY h.timestamp DESC
                        LIMIT ? OFFSET ?
                    """
                    params = [sample_seconds] + params + [limit, offset]
                else:
                    query = f"""
                        SELECT
                            h.id,
                            h.signal_id,
                            c.signal_name,
                            c.description,
                            c.group_name,
                            c.unit,
                            h.value,
                            h.raw_value,
                            h.timestamp
                        FROM analog_history h
                        LEFT JOIN signals_catalog c ON h.signal_id = c.signal_id
                        {where_clause}
                        ORDER BY h.timestamp DESC
                        LIMIT ? OFFSET ?
                    """
                    params.extend([limit, offset])

                cursor.execute(query, params)
                rows = cursor.fetchall()

                result = []
                for row in rows:
                    result.append({
                        "id": row["id"],
                        "signal_id": row["signal_id"],
                        "signal_name": row["signal_name"],
                        "description": row["description"],
                        "group": row["group_name"],
                        "unit": row["unit"],
                        "value": row["value"],
                        "raw_value": row["raw_value"],
                        "timestamp": row["timestamp"]
                    })
                return result
        except Exception as e:
            logger.error(f"❌ Error obteniendo histórico analógico: {e}")
            return []

    def get_event_history(self, event_id: Optional[str] = None, limit: int = 100,
                          offset: int = 0, start_date: datetime = None,
                          end_date: datetime = None) -> List[Dict[str, Any]]:
        """
        Obtiene el histórico de eventos.
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                query = """
                    SELECT
                        h.id,
                        h.event_id,
                        c.description,
                        c.group_name,
                        h.timestamp
                    FROM events_history h
                    LEFT JOIN events_catalog c ON h.event_id = c.event_id
                    WHERE 1=1
                """
                params = []

                if event_id:
                    query += " AND h.event_id = ?"
                    params.append(event_id)

                if start_date:
                    query += " AND h.timestamp >= ?"
                    params.append(start_date.isoformat())

                if end_date:
                    query += " AND h.timestamp <= ?"
                    params.append(end_date.isoformat())

                query += " ORDER BY h.timestamp DESC LIMIT ? OFFSET ?"
                params.extend([limit, offset])

                cursor.execute(query, params)
                rows = cursor.fetchall()

                result = []
                for row in rows:
                    result.append({
                        "id": row["id"],
                        "event_id": row["event_id"],
                        "description": row["description"],
                        "group": row["group_name"],
                        "timestamp": row["timestamp"]
                    })
                return result
        except Exception as e:
            logger.error(f"❌ Error obteniendo histórico de eventos: {e}")
            return []
    
    def insert_alarm_state_change(self, alarm_id: str, state: int, 
                                  previous_state: Optional[int] = None) -> bool:
        """
        Inserta un cambio de estado de alarma en el histórico.
        
        Args:
            alarm_id: ID de la alarma
            state: Nuevo estado (0-4)
            previous_state: Estado anterior (opcional, se obtiene automáticamente si no se proporciona)
        
        Returns:
            True si se insertó correctamente
        """
        try:
            # Si no se proporciona el estado anterior, obtenerlo de la BD
            if previous_state is None:
                previous_state = self.get_alarm_last_state(alarm_id)
            
            # Solo insertar si el estado cambió
            if previous_state is not None and previous_state == state:
                return False  # No hay cambio, no insertar
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO alarms_history (alarm_id, state, previous_state, timestamp)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                """, (alarm_id, state, previous_state))
                conn.commit()
                
                logger.debug(f"📝 Cambio de estado registrado: alarma {alarm_id} {previous_state} → {state}")
                return True
        except Exception as e:
            logger.error(f"❌ Error insertando cambio de estado para alarma {alarm_id}: {e}")
            return False
    
    def get_alarm_history(self, alarm_id: str = None, limit: int = 100, 
                         offset: int = 0, state: int = None,
                         start_date: datetime = None, end_date: datetime = None) -> List[Dict[str, Any]]:
        """
        Obtiene el histórico de cambios de estado de alarmas.
        
        Args:
            alarm_id: ID de alarma específica (None para todas)
            limit: Número máximo de registros a retornar
            offset: Offset para paginación
            state: Filtrar por estado específico
            start_date: Fecha de inicio para filtrar
            end_date: Fecha de fin para filtrar
        
        Returns:
            Lista de diccionarios con los registros del histórico
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                # Construir query dinámicamente
                query = """
                    SELECT 
                        h.id,
                        h.alarm_id,
                        a.description,
                        a.group_name,
                        h.state,
                        h.previous_state,
                        h.timestamp
                    FROM alarms_history h
                    LEFT JOIN alarms_catalog a ON h.alarm_id = a.alarm_id
                    WHERE 1=1 AND h.alarm_id != '0'
                """
                params = []
                # Excluir alarma 0 (watchdog interno PLC) de las consultas

                if alarm_id:
                    query += " AND h.alarm_id = ?"
                    params.append(alarm_id)
                
                if state is not None:
                    query += " AND h.state = ?"
                    params.append(state)
                
                if start_date:
                    query += " AND h.timestamp >= ?"
                    params.append(start_date.isoformat())
                
                if end_date:
                    query += " AND h.timestamp <= ?"
                    params.append(end_date.isoformat())
                
                query += " ORDER BY h.timestamp DESC LIMIT ? OFFSET ?"
                params.extend([limit, offset])
                
                cursor.execute(query, params)
                rows = cursor.fetchall()
                
                state_names = {
                    0: "NO ACTIVE",
                    1: "TRIGGERED - NOT ACKNOWLEDGE",
                    2: "TRIGGERED - ACKNOWLEDGE",
                    3: "UNTRIGGERED - NOT ACKNOWLEDGE",
                    4: "UNTRIGGERED - ACKNOWLEDGE",
                }
                connection_alarm_ids = {"PLC_CONNECTION"}

                # Convertir a lista de diccionarios
                result = []
                for row in rows:
                    state_value = row["state"]
                    alarm_id_value = row["alarm_id"]
                    state_name = state_names.get(state_value)
                    if alarm_id_value in connection_alarm_ids:
                        if state_value == 0:
                            state_name = "CONNECTED"
                        elif state_value == 1:
                            state_name = "DISCONNECTED"
                    result.append({
                        "id": row["id"],
                        "alarm_id": alarm_id_value,
                        "description": row["description"],
                        "group": row["group_name"],
                        "state": state_value,
                        "state_name": state_name,
                        "previous_state": row["previous_state"],
                        "timestamp": row["timestamp"]
                    })
                
                return result
        except Exception as e:
            logger.error(f"❌ Error obteniendo histórico de alarmas: {e}")
            return []
    
    def get_alarm_statistics(self, alarm_id: str = None, 
                            start_date: datetime = None, 
                            end_date: datetime = None) -> Dict[str, Any]:
        """
        Obtiene estadísticas de alarmas.
        
        Returns:
            Diccionario con estadísticas (total cambios, por estado, etc.)
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                query = """
                    SELECT 
                        COUNT(*) as total_changes,
                        COUNT(DISTINCT alarm_id) as unique_alarms,
                        SUM(CASE WHEN state = 0 THEN 1 ELSE 0 END) as no_active_count,
                        SUM(CASE WHEN state = 1 THEN 1 ELSE 0 END) as active_count,
                        SUM(CASE WHEN state = 2 THEN 1 ELSE 0 END) as acknowledged_count,
                        SUM(CASE WHEN state = 3 THEN 1 ELSE 0 END) as reset_count,
                        SUM(CASE WHEN state = 4 THEN 1 ELSE 0 END) as acknowledged_reset_count
                    FROM alarms_history
                    WHERE 1=1 AND alarm_id != '0'
                """
                params = []

                if alarm_id:
                    query += " AND alarm_id = ?"
                    params.append(alarm_id)
                
                if start_date:
                    query += " AND timestamp >= ?"
                    params.append(start_date.isoformat())
                
                if end_date:
                    query += " AND timestamp <= ?"
                    params.append(end_date.isoformat())
                
                cursor.execute(query, params)
                row = cursor.fetchone()
                
                return {
                    "total_changes": row["total_changes"],
                    "unique_alarms": row["unique_alarms"],
                    "by_state": {
                        "no_active": row["no_active_count"],
                        "active": row["active_count"],
                        "acknowledged": row["acknowledged_count"],
                        "reset": row["reset_count"],
                        "acknowledged_reset": row["acknowledged_reset_count"]
                    }
                }
        except Exception as e:
            logger.error(f"❌ Error obteniendo estadísticas: {e}")
            return {}

    def purge_old_history(self, keep_days: int = 90, vacuum: bool = False) -> Dict[str, int]:
        """
        Borra registros antiguos de las 3 tablas _history (retención en días).
        Útil para evitar que la BD crezca sin límite.

        Args:
            keep_days: Conservar solo los últimos N días (por defecto 90).
            vacuum: Si True, ejecuta VACUUM después para recuperar espacio en disco.

        Returns:
            Dict con número de filas borradas por tabla: alarms_history, events_history, analog_history.
        """
        if keep_days < 1:
            keep_days = 1
        cutoff = (datetime.utcnow() - timedelta(days=keep_days)).strftime("%Y-%m-%d %H:%M:%S")
        result = {"alarms_history": 0, "events_history": 0, "analog_history": 0}
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM alarms_history WHERE timestamp < ?", (cutoff,)
                )
                result["alarms_history"] = cursor.rowcount
                cursor.execute(
                    "DELETE FROM events_history WHERE timestamp < ?", (cutoff,)
                )
                result["events_history"] = cursor.rowcount
                cursor.execute(
                    "DELETE FROM analog_history WHERE timestamp < ?", (cutoff,)
                )
                result["analog_history"] = cursor.rowcount
                conn.commit()
            if vacuum:
                with self._get_connection() as conn:
                    conn.execute("VACUUM")
                logger.info("✅ Purga completada y VACUUM ejecutado")
            else:
                logger.info(
                    f"✅ Purga completada (antigüedad > {keep_days} días): "
                    f"alarms={result['alarms_history']}, events={result['events_history']}, analog={result['analog_history']}"
                )
        except Exception as e:
            logger.error(f"❌ Error en purge_old_history: {e}")
        return result
