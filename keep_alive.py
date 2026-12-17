import time
import threading
import requests
import socket
from session_manager import guardar_cookies
from config import URL_INTERNA, HEADERS
import time
import threading
import requests
import socket
import random
from session_manager import guardar_cookies
from config import URL_INTERNA, HEADERS
from horario import en_horario


def iniciar_keep_alive(session, usuario_login, login_func,bot_activo):
    def mantener_sesion():
        tiempo_ultimo_login = time.time()

        while True:
            time.sleep(900)  # sigue chequeando cada 2.5 min

            if not en_horario():
                continue

            tiempo_actual = time.time()
            tiempo_transcurrido = tiempo_actual - tiempo_ultimo_login

            if tiempo_transcurrido >= 2 * 3600:  # 2 horas
                print(f"⏱️ Tiempo excedido para {usuario_login['NombreUsuario']}, reiniciando sesión.")
                nueva_sesion = login_func(usuario_login)
                if nueva_sesion:
                    session.cookies = nueva_sesion.cookies
                    guardar_cookies(usuario_login['NombreUsuario'], session)
                    tiempo_ultimo_login = time.time()
                    print(f"♻️ Sesión reiniciada por tiempo para {usuario_login['NombreUsuario']}.")
                else:
                    print(f"❌ Falló relogin por tiempo para {usuario_login['NombreUsuario']}.")
                continue

            if not bot_activo.is_set():
                try:
                    timeout = random.uniform(10, 35)
                    response = session.get("https://www.afpnet.com.pe/Seguridad/KeepAlive", headers={
                        **HEADERS,
                        "X-Requested-With": "XMLHttpRequest"
                    }, timeout=timeout)

                    if response.status_code == 200 and "Iniciar Sesión" not in response.text:
                        print(f"🔁 Sesión mantenida viva para {usuario_login['NombreUsuario']}.")
                    else:
                        print(f"⚠️ Sesión posiblemente vencida para {usuario_login['NombreUsuario']}")
                        nueva_sesion = login_func(usuario_login)
                        if nueva_sesion:
                            session.cookies = nueva_sesion.cookies
                            guardar_cookies(usuario_login['NombreUsuario'], session)
                            tiempo_ultimo_login = time.time()
                            print(f"🔄 Sesión reactivada correctamente para {usuario_login['NombreUsuario']}.")
                        else:
                            print(f"❌ Falló el intento de relogin para {usuario_login['NombreUsuario']}.")

                except (requests.exceptions.RequestException, socket.gaierror) as e:
                    print(f"🌐 Error de red en keep-alive para {usuario_login['NombreUsuario']}: {e}")
                    nueva_sesion = login_func(usuario_login)
                    if nueva_sesion:
                        session.cookies = nueva_sesion.cookies
                        guardar_cookies(usuario_login['NombreUsuario'], session)
                        tiempo_ultimo_login = time.time()
                        print(f"🔄 Sesión reactivada correctamente tras error de red.")
                    else:
                        print(f"❌ Falló el intento de relogin tras error de red.")

                except Exception as e:
                    print(f"❌ Excepción general en keep-alive: {e}")
            else:
                print(f"⏳ Saltando keep-alive para {usuario_login['NombreUsuario']} (bot activo)")

    hilo = threading.Thread(target=mantener_sesion, daemon=True)
    hilo.start()
