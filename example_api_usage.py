"""
Ejemplo de cómo usar la API desde el AMS o cualquier cliente.
Este archivo muestra ejemplos de uso de la API REST.
"""
import requests
import json
from datetime import datetime, timedelta

# URL base de la API
API_BASE_URL = "http://localhost:8000/api"

def example_get_last_100_alarms():
    """Ejemplo: Obtener las últimas 100 alarmas"""
    print("📊 Obteniendo últimas 100 alarmas...")
    response = requests.get(f"{API_BASE_URL}/alarms/history?limit=100")
    
    if response.status_code == 200:
        data = response.json()
        print(f"✅ Encontradas {data['count']} alarmas")
        print(f"\nPrimeras 5 alarmas:")
        for alarm in data['data'][:5]:
            print(f"  - Alarma {alarm['alarm_id']}: {alarm['description']}")
            print(f"    Estado: {alarm['state']} (anterior: {alarm['previous_state']})")
            print(f"    Timestamp: {alarm['timestamp']}")
            print()
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

def example_get_alarm_history(alarm_id: str):
    """Ejemplo: Obtener histórico de una alarma específica"""
    print(f"📊 Obteniendo histórico de alarma {alarm_id}...")
    response = requests.get(f"{API_BASE_URL}/alarms/{alarm_id}/history?limit=50")
    
    if response.status_code == 200:
        data = response.json()
        print(f"✅ Encontrados {data['count']} cambios de estado")
        print(f"\nHistórico de cambios:")
        for change in data['data']:
            print(f"  - {change['timestamp']}: {change['previous_state']} → {change['state']}")
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

def example_get_active_alarms():
    """Ejemplo: Obtener solo alarmas activas (state=1)"""
    print("📊 Obteniendo alarmas activas...")
    response = requests.get(f"{API_BASE_URL}/alarms/history?state=1&limit=100")
    
    if response.status_code == 200:
        data = response.json()
        print(f"✅ Encontradas {data['count']} alarmas activas")
        for alarm in data['data']:
            print(f"  - Alarma {alarm['alarm_id']}: {alarm['description']}")
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

def example_get_alarms_by_date_range():
    """Ejemplo: Obtener alarmas en un rango de fechas"""
    # Últimas 24 horas
    end_date = datetime.now()
    start_date = end_date - timedelta(days=1)
    
    start_str = start_date.strftime("%Y-%m-%dT%H:%M:%S")
    end_str = end_date.strftime("%Y-%m-%dT%H:%M:%S")
    
    print(f"📊 Obteniendo alarmas desde {start_str} hasta {end_str}...")
    response = requests.get(
        f"{API_BASE_URL}/alarms/history",
        params={
            "start_date": start_str,
            "end_date": end_str,
            "limit": 100
        }
    )
    
    if response.status_code == 200:
        data = response.json()
        print(f"✅ Encontradas {data['count']} alarmas en el rango de fechas")
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

def example_get_statistics():
    """Ejemplo: Obtener estadísticas de alarmas"""
    print("📊 Obteniendo estadísticas...")
    response = requests.get(f"{API_BASE_URL}/alarms/statistics")
    
    if response.status_code == 200:
        data = response.json()
        stats = data['data']
        print(f"✅ Estadísticas:")
        print(f"  - Total de cambios: {stats['total_changes']}")
        print(f"  - Alarmas únicas: {stats['unique_alarms']}")
        print(f"  - Por estado:")
        print(f"    * No activas: {stats['by_state']['no_active']}")
        print(f"    * Activas: {stats['by_state']['active']}")
        print(f"    * Reconocidas: {stats['by_state']['acknowledged']}")
        print(f"    * Reseteadas: {stats['by_state']['reset']}")
        print(f"    * Reconocidas y reseteadas: {stats['by_state']['acknowledged_reset']}")
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

def example_get_catalog():
    """Ejemplo: Obtener catálogo completo de alarmas"""
    print("📊 Obteniendo catálogo de alarmas...")
    response = requests.get(f"{API_BASE_URL}/alarms/catalog")
    
    if response.status_code == 200:
        data = response.json()
        print(f"✅ Catálogo con {data['count']} alarmas")
        print(f"\nPrimeras 10 alarmas:")
        for alarm in data['data'][:10]:
            print(f"  - {alarm['alarm_id']}: {alarm['description']} ({alarm['group']})")
    else:
        print(f"❌ Error: {response.status_code} - {response.text}")

if __name__ == "__main__":
    print("🚀 === EJEMPLOS DE USO DE LA API ===")
    print("")
    print("Asegúrate de que el servidor API esté corriendo en http://localhost:8000")
    print("")
    
    try:
        # Verificar que el servidor esté disponible
        response = requests.get("http://localhost:8000/health", timeout=2)
        if response.status_code != 200:
            print("❌ El servidor no está respondiendo correctamente")
            exit(1)
    except requests.exceptions.RequestException:
        print("❌ No se puede conectar al servidor. ¿Está corriendo?")
        print("   Ejecuta: python api_server.py")
        exit(1)
    
    print("✅ Servidor disponible\n")
    
    # Ejecutar ejemplos
    print("=" * 60)
    example_get_last_100_alarms()
    
    print("=" * 60)
    example_get_alarm_history("41")
    
    print("=" * 60)
    example_get_active_alarms()
    
    print("=" * 60)
    example_get_statistics()
    
    print("=" * 60)
    example_get_catalog()
    
    print("\n✅ Ejemplos completados")
