from multiprocessing import Manager, Process
from session_manager import login, cargar_cookies, sesion_activa, session
from keep_alive import iniciar_keep_alive
from config import URL_INTERNA, HEADERS, HORA_LIMITE_APAGADO, USUARIOS_LOGIN
from consulta_masiva import consultar_afiliado_masivo, procesar_y_guardar_respuesta
from conexion import obtener_conexion
from threading import Event
from datetime import datetime, time as dtime

import requests
import time

global_cookies_store = {}

def es_hora_limite():
    try:
        h, m = map(int, HORA_LIMITE_APAGADO.split(":"))
        limite = dtime(h, m)
        return limite <= datetime.now().time() <= dtime.max
    except Exception as e:
        return dtime(16, 0) <= datetime.now().time() <= dtime.max

def actualizar_flag_detalle(id_peticion, dni):
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        # Usamos UPDLOCK y ROWLOCK para que solo se bloquee la fila específica
        # y no toda la página de datos o la tabla.
        cursor.execute("""
            UPDATE MASIVO_DETALLE_PETICION_AFP WITH (UPDLOCK, ROWLOCK)
            SET FLAG = 1
            WHERE IDPETICION = ? AND DNICONSULTA = ?
        """, (id_peticion, dni))
        conn.commit()


def marcar_detalles_como_tomados(id_peticion):
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        # Aquí es vital el ROWLOCK porque podrías estar actualizando muchas filas
        # de una sola petición mientras otros procesos insertan respuestas.
        cursor.execute("""
            UPDATE MASIVO_DETALLE_PETICION_AFP WITH (UPDLOCK, ROWLOCK)
            SET PETICIONTOMADA = 1
            WHERE IDPETICION = ?
        """, (id_peticion,))
        conn.commit()

def procesar_peticion_masivo():
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        cursor.execute("EXEC SP_MASIVO_PROCESAR_PETICION_AFP")
        if cursor.description:
            filas = cursor.fetchall()
            if filas:
                id_peticion = filas[0][2]
                lista_dnis = [fila[1] for fila in filas]
                return id_peticion, lista_dnis
    return None, []


def escuchar_peticion_masivo():
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        cursor.execute("EXEC SP_ESCUCHAR_PETICION_AFP_MASIVO")
        if cursor.description:
            fila = cursor.fetchone()
            if fila:
                return fila[0]
    return None


def finalizar_peticion(id_peticion):
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        cursor.execute("EXEC SP_MASIVO_FINALIZAR_PETICION_AFP ?", id_peticion)
        conn.commit()


def obtener_dnis_por_orden(id_peticion, orden):
    with obtener_conexion() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DNICONSULTA, ID_DNI
            FROM MASIVO_DETALLE_PETICION_AFP
            WHERE IDPETICION = ? AND ORDEN = ? AND FLAG = 0
        """, (id_peticion, orden))
        return cursor.fetchall() 

def iniciar_bot(usuario_login, bot_index, shared_data):
    global session
    
    session = requests.Session()
    session.headers.update(HEADERS)
    bot_activo = Event()
    print(f"\n🚀 Iniciando bot {bot_index} para {usuario_login['NombreUsuario']}...")
    tiempo_ultimo_login = time.time()

    # Esperar hasta tener sesión activa válida
    while True:
        if cargar_cookies(usuario_login['NombreUsuario'], session) and sesion_activa(session):
            print(f"🟢 Sesión activa desde cookies para {usuario_login['NombreUsuario']}")
            break
        else:
            nueva_sesion = login(usuario_login)
            if nueva_sesion:
                session = nueva_sesion
                tiempo_ultimo_login = time.time()
                break
            else:
                print(f"⏳ Reintentando login para {usuario_login['NombreUsuario']} en 5 segundos...")
                time.sleep(5)

    iniciar_keep_alive(session, usuario_login, login, bot_activo)
    print(f"✅ Bot {bot_index} listo para {usuario_login['NombreUsuario']} y escuchando...")

    id_peticion_actual = None

    while True:
        if es_hora_limite():
            print(f"🛑 {datetime.now().strftime('%H:%M:%S')} → Bot {bot_index} finaliza por límite horario.")
            break

        # Verificación y recuperación de sesión
        if not sesion_activa(session):
            print(f"🔒 Sesión inválida en Bot {bot_index}, haciendo login...")
            nueva_sesion = login(usuario_login)
            if nueva_sesion:
                session = nueva_sesion
                tiempo_ultimo_login = time.time()
                print(f"🔄 Sesión renovada para {usuario_login['NombreUsuario']}")
            else:
                print(f"⚠️ No se pudo renovar sesión. Esperando...")
                time.sleep(5)
                continue

        # Renovación periódica (2 horas)
        if time.time() - tiempo_ultimo_login >= 2 * 3600:
            print(f"♻️ Tiempo máximo de sesión alcanzado en Bot {bot_index}, relogueando...")
            nueva_sesion = login(usuario_login)
            if nueva_sesion:
                session = nueva_sesion
                tiempo_ultimo_login = time.time()
                print(f"🔄 Sesión renovada manualmente en Bot {bot_index}")
            else:
                time.sleep(5)
                continue

        # 1. BOT 0: Escuchar nuevas peticiones solo si no hay una activa
        if bot_index == 0 and shared_data["id_peticion"] is None:
            nueva_peticion = escuchar_peticion_masivo()
            if nueva_peticion:
                print(f"📥 Bot 0 detectó nueva petición: {nueva_peticion}")
                _, _ = procesar_peticion_masivo()
                marcar_detalles_como_tomados(nueva_peticion)
                
                # Inicializar el estado de todos los bots en False antes de publicar el ID
                shared_data["procesados"] = {str(i): False for i in range(5)}
                shared_data["id_peticion"] = nueva_peticion
            else:
                time.sleep(0.5)
                continue

        id_peticion = shared_data["id_peticion"]

        # Si no hay petición activa globalmente, limpiar estado local y continuar
        if id_peticion is None:
            id_peticion_actual = None
            time.sleep(0.5)
            continue

        # Sincronización de nueva petición detectada
        if id_peticion != id_peticion_actual:
            id_peticion_actual = id_peticion

        # 2. PROCESAMIENTO DE DNIs POR CADA WORKER
        if not shared_data["procesados"].get(str(bot_index), False):
            lista_dnis = obtener_dnis_por_orden(id_peticion, bot_index)
            
            if lista_dnis:
                print(f"📋 Bot {bot_index} recibió {len(lista_dnis)} DNIs para Petición {id_peticion}.")

                for dni, id_dni in lista_dnis:
                    if es_hora_limite():
                        break
                    
                    print(f"🔎 Bot {bot_index} procesando DNI: {dni}")
                    bot_activo.set()
                    try:
                        resultado = consultar_afiliado_masivo(dni, session)
                        if resultado == "RELOGIN":
                            session = login(usuario_login)
                            if session:
                                resultado = consultar_afiliado_masivo(dni, session)
                    except Exception as e:
                        print(f"❌ Excepción procesando DNI {dni}: {e}")
                        resultado = None
                    finally:
                        bot_activo.clear()

                    if not resultado or resultado == "RELOGIN":
                        print(f"⚠️ Bot {bot_index} falló en DNI {dni}.")
                        continue

                    procesar_y_guardar_respuesta(resultado, id_peticion, dni, id_dni)
            else:
                print(f"ℹ️ Bot {bot_index} no tiene DNIs pendientes para Petición {id_peticion}.")

            # Marcamos a este worker como terminado para esta petición
            procesados_temp = dict(shared_data["procesados"])
            procesados_temp[str(bot_index)] = True
            shared_data["procesados"] = procesados_temp

        # 3. BOT 0: Cierre seguro de petición sin bloqueos infinitos
        if bot_index == 0 and id_peticion is not None:
            todos_listos = all(shared_data["procesados"].get(str(i), False) for i in range(5))
            
            if todos_listos:
                print(f"✅ Todos los bots terminaron la petición {id_peticion}")
                finalizar_peticion(id_peticion)
                
                # Liberar completamente la petición para permitir que escuchar_peticion_masivo capture la siguiente
                id_peticion_actual = None
                shared_data["procesados"] = {str(i): False for i in range(5)}
                shared_data["id_peticion"] = None

        time.sleep(0.5)


if __name__ == "__main__":

    usuarios = USUARIOS_LOGIN 

    manager = Manager()
    shared_data = manager.dict()
    shared_data["id_peticion"] = None
    shared_data["procesados"] = manager.dict()
    procesos = []

    for i in range(5):
        p = Process(target=iniciar_bot, args=(usuarios[i], i, shared_data))
        p.start()
        procesos.append(p)

    for p in procesos:
        p.join()
