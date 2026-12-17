from datetime import datetime, time
from zoneinfo import ZoneInfo

from config import HORA_LIMITE_APAGADO


ZONA_PERU = ZoneInfo("America/Lima")
HORA_INICIO = time(5, 0)


def en_horario():
    hora_actual = datetime.now(ZONA_PERU).time()
    hora_fin = time.fromisoformat(HORA_LIMITE_APAGADO)
    return HORA_INICIO <= hora_actual < hora_fin
