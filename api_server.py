"""
API REST para consultar el histórico de alarmas.
Usa FastAPI para una API moderna con documentación automática.
"""
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from database import Database
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Alarms History API",
    description="API para consultar el histórico de cambios de estado de alarmas",
    version="1.0.0"
)

# Configurar CORS para permitir peticiones desde el frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # En producción, especificar dominios permitidos
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Importar configuración
from config import DATABASE_PATH, API_HOST, API_PORT

# Inicializar base de datos
db = Database(DATABASE_PATH)

@app.get("/")
async def root():
    """Endpoint raíz con información de la API"""
    return {
        "name": "Alarms History API",
        "version": "1.0.0",
        "description": "API para consultar el histórico de cambios de estado de alarmas",
        "endpoints": {
            "history": "/api/alarms/history",
            "alarm_history": "/api/alarms/{alarm_id}/history",
            "statistics": "/api/alarms/statistics",
            "events_history": "/api/events",
            "analog_history": "/api/signals/analog/history",
            "analog_catalog": "/api/signals/analog/catalog",
            "docs": "/docs"
        }
    }

@app.get("/api/alarms/history")
async def get_alarms_history(
    limit: int = Query(100, ge=1, le=1000, description="Número máximo de registros a retornar"),
    offset: int = Query(0, ge=0, description="Offset para paginación"),
    alarm_id: Optional[str] = Query(None, description="ID de alarma específica para filtrar"),
    state: Optional[int] = Query(None, ge=0, le=4, description="Filtrar por estado (0-4)"),
    start_date: Optional[str] = Query(None, description="Fecha de inicio (ISO format: YYYY-MM-DDTHH:MM:SS)"),
    end_date: Optional[str] = Query(None, description="Fecha de fin (ISO format: YYYY-MM-DDTHH:MM:SS)")
):
    """
    Obtiene el histórico de cambios de estado de alarmas.
    
    Ejemplos:
    - Últimas 100 alarmas: GET /api/alarms/history?limit=100
    - Alarmas de una alarma específica: GET /api/alarms/history?alarm_id=41
    - Alarmas activas: GET /api/alarms/history?state=1
    - Alarmas en un rango de fechas: GET /api/alarms/history?start_date=2024-01-01T00:00:00&end_date=2024-01-31T23:59:59
    """
    try:
        # Parsear fechas si se proporcionan
        start_dt = None
        end_dt = None
        
        if start_date:
            try:
                start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de inicio inválido. Use ISO format: YYYY-MM-DDTHH:MM:SS")
        
        if end_date:
            try:
                end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de fin inválido. Use ISO format: YYYY-MM-DDTHH:MM:SS")
        
        # Obtener histórico
        history = db.get_alarm_history(
            alarm_id=alarm_id,
            limit=limit,
            offset=offset,
            state=state,
            start_date=start_dt,
            end_date=end_dt
        )
        
        return {
            "success": True,
            "count": len(history),
            "limit": limit,
            "offset": offset,
            "data": history
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error obteniendo histórico: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/alarms/{alarm_id}/history")
async def get_alarm_history(
    alarm_id: str,
    limit: int = Query(100, ge=1, le=1000, description="Número máximo de registros a retornar"),
    offset: int = Query(0, ge=0, description="Offset para paginación")
):
    """
    Obtiene el histórico de cambios de estado de una alarma específica.
    
    Ejemplo:
    - Histórico de alarma 41: GET /api/alarms/41/history?limit=50
    """
    try:
        history = db.get_alarm_history(
            alarm_id=alarm_id,
            limit=limit,
            offset=offset
        )
        
        return {
            "success": True,
            "alarm_id": alarm_id,
            "count": len(history),
            "limit": limit,
            "offset": offset,
            "data": history
        }
    
    except Exception as e:
        logger.error(f"❌ Error obteniendo histórico de alarma {alarm_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/alarms/statistics")
async def get_alarms_statistics(
    alarm_id: Optional[str] = Query(None, description="ID de alarma específica para filtrar"),
    start_date: Optional[str] = Query(None, description="Fecha de inicio (ISO format)"),
    end_date: Optional[str] = Query(None, description="Fecha de fin (ISO format)")
):
    """
    Obtiene estadísticas de cambios de estado de alarmas.
    
    Ejemplo:
    - Estadísticas generales: GET /api/alarms/statistics
    - Estadísticas de una alarma: GET /api/alarms/statistics?alarm_id=41
    - Estadísticas en un rango: GET /api/alarms/statistics?start_date=2024-01-01T00:00:00&end_date=2024-01-31T23:59:59
    """
    try:
        # Parsear fechas si se proporcionan
        start_dt = None
        end_dt = None
        
        if start_date:
            try:
                start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de inicio inválido")
        
        if end_date:
            try:
                end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de fin inválido")
        
        stats = db.get_alarm_statistics(
            alarm_id=alarm_id,
            start_date=start_dt,
            end_date=end_dt
        )
        
        return {
            "success": True,
            "data": stats
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error obteniendo estadísticas: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/alarms/catalog")
async def get_alarms_catalog():
    """
    Obtiene el catálogo completo de alarmas.
    """
    try:
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT 
                    alarm_id,
                    description,
                    group_name,
                    type,
                    signal_id,
                    operator,
                    condition_value
                FROM alarms_catalog
                ORDER BY alarm_id
            """)
            rows = cursor.fetchall()
            
            catalog = []
            for row in rows:
                catalog.append({
                    "alarm_id": row["alarm_id"],
                    "description": row["description"],
                    "group": row["group_name"],
                    "type": row["type"],
                    "signal_id": row["signal_id"],
                    "operator": row["operator"],
                    "condition": row["condition_value"]
                })
            
            return {
                "success": True,
                "count": len(catalog),
                "data": catalog
            }
    
    except Exception as e:
        logger.error(f"❌ Error obteniendo catálogo: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/events")
async def get_events_history(
    limit: int = Query(100, ge=1, le=5000, description="Número máximo de registros a retornar"),
    offset: int = Query(0, ge=0, description="Offset para paginación"),
    event_id: Optional[str] = Query(None, description="ID de evento específico para filtrar"),
    start_date: Optional[str] = Query(None, description="Fecha de inicio (ISO format: YYYY-MM-DDTHH:MM:SS)"),
    end_date: Optional[str] = Query(None, description="Fecha de fin (ISO format: YYYY-MM-DDTHH:MM:SS)")
):
    """
    Obtiene el histórico de eventos.
    """
    try:
        start_dt = None
        end_dt = None

        if start_date:
            try:
                start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de inicio inválido. Use ISO format: YYYY-MM-DDTHH:MM:SS")

        if end_date:
            try:
                end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de fin inválido. Use ISO format: YYYY-MM-DDTHH:MM:SS")

        history = db.get_event_history(
            event_id=event_id,
            limit=limit,
            offset=offset,
            start_date=start_dt,
            end_date=end_dt
        )

        # Mantener formato simple para el frontend existente
        return history
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error obteniendo histórico de eventos: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/signals/analog/history")
async def get_analog_history(
    limit: Optional[int] = Query(None, ge=1, le=5000, description="Número máximo de registros a retornar"),
    offset: int = Query(0, ge=0, description="Offset para paginación"),
    signal_id: Optional[str] = Query(None, description="ID de señal específica (o lista separada por comas)"),
    start_date: Optional[str] = Query(None, description="Fecha de inicio (ISO format)"),
    end_date: Optional[str] = Query(None, description="Fecha de fin (ISO format)"),
    range_hours: Optional[int] = Query(None, ge=1, description="Rango hacia atrás en horas"),
    range_days: Optional[int] = Query(None, ge=1, description="Rango hacia atrás en días")
):
    """
    Obtiene el histórico de señales analógicas.

    Ejemplo:
    - Últimas 200 muestras: GET /api/signals/analog/history?limit=200
    """
    try:
        start_dt = None
        end_dt = None

        if start_date:
            try:
                start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de inicio inválido")

        if end_date:
            try:
                end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            except ValueError:
                raise HTTPException(status_code=400, detail="Formato de fecha de fin inválido")

        sample_minutes = None
        if range_days is not None:
            start_dt = datetime.utcnow() - timedelta(days=range_days)
            sample_minutes = 45
        elif range_hours is not None:
            start_dt = datetime.utcnow() - timedelta(hours=range_hours)
            sample_minutes = 15

        signal_ids = None
        if signal_id:
            if "," in signal_id:
                signal_ids = [item.strip() for item in signal_id.split(",") if item.strip()]
            else:
                signal_ids = signal_id.strip()

        if limit is None:
            if sample_minutes is not None:
                signal_count = len(signal_ids) if isinstance(signal_ids, list) else (1 if signal_ids else 1)
                if range_days is not None:
                    buckets = int((range_days * 24 * 60) / sample_minutes) + 1
                elif range_hours is not None:
                    buckets = int((range_hours * 60) / sample_minutes) + 1
                else:
                    buckets = 100
                limit = min(5000, max(100, buckets * signal_count))
            else:
                limit = 100

        history = db.get_analog_history(
            signal_id=signal_ids,
            limit=limit,
            offset=offset,
            start_date=start_dt,
            end_date=end_dt,
            sample_minutes=sample_minutes
        )

        return {
            "success": True,
            "count": len(history),
            "limit": limit,
            "offset": offset,
            "data": history
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error obteniendo histórico analógico: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/api/signals/analog/catalog")
async def get_analog_catalog():
    """
    Obtiene el catálogo de señales analógicas.
    """
    try:
        with db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    signal_id,
                    signal_name,
                    description,
                    group_name,
                    unit,
                    direction,
                    signal_type,
                    number_array,
                    position,
                    min,
                    max,
                    hh,
                    h,
                    l,
                    ll
                FROM signals_catalog
                WHERE UPPER(signal_type) IN ('ANALOG', 'WORD')
                ORDER BY signal_id
            """)
            rows = cursor.fetchall()

            catalog = []
            for row in rows:
                catalog.append({
                    "signal_id": row["signal_id"],
                    "signal_name": row["signal_name"],
                    "description": row["description"],
                    "group": row["group_name"],
                    "unit": row["unit"],
                    "direction": row["direction"],
                    "type": row["signal_type"],
                    "number_array": row["number_array"],
                    "position": row["position"],
                    "min": row["min"],
                    "max": row["max"],
                    "hh": row["hh"],
                    "h": row["h"],
                    "l": row["l"],
                    "ll": row["ll"]
                })

            return {
                "success": True,
                "count": len(catalog),
                "data": catalog
            }
    except Exception as e:
        logger.error(f"❌ Error obteniendo catálogo analógico: {e}")
        raise HTTPException(status_code=500, detail=f"Error interno del servidor: {str(e)}")

@app.get("/health")
async def health_check():
    """Endpoint de salud para verificar que el servidor está funcionando"""
    return {
        "status": "healthy",
        "database": "connected"
    }

if __name__ == "__main__":
    import uvicorn
    logger.info("🚀 === API SERVER DE HISTÓRICO DE ALARMAS ===")
    logger.info("")
    logger.info(f"📖 Documentación disponible en: http://{API_HOST}:{API_PORT}/docs")
    logger.info(f"🔌 API disponible en: http://{API_HOST}:{API_PORT}/api")
    logger.info("")
    uvicorn.run(app, host=API_HOST, port=API_PORT)
