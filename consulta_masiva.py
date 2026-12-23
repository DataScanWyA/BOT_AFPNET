import html
from lxml import html as lxml_html  # Usado para parsear XPath con .fromstring
import unicodedata
from datetime import datetime
import requests
from bs4 import BeautifulSoup

from conexion import obtener_conexion
from config import HEADERS


URL_CONSULTA = "https://www.afpnet.com.pe/GestionarAfiliado/Afiliado/ConsultarAfiliado"
URL_POST = "https://www.afpnet.com.pe/GestionarAfiliado/Afiliado/ConsultarAfiliado"
TIMEOUT_AFP = (10, 30)  # conexión, lectura (segundos)
INTENTOS_CONSULTA = 2


def vacio_a_null(valor):
    return valor if valor else None


def insertar_respuesta_nula(id_peticion, dni, id_dni):
    print(f"⚠️ Insertando registro nulo para DNI {dni}...")

    with obtener_conexion() as conn:
        cursor = conn.cursor()
        cursor.execute("EXEC SP_MASIVO_INSERTAR_RESPUESTA_AFP ?, ?, ?", (id_peticion, dni, id_dni))
        conn.commit()
    return True


def limpiar_texto(texto):
    """
    1. Corrige '&&#' a '&#' por si el origen duplica ampersands.
    2. Decodifica entidades HTML (ej: '&#xD1;' -> 'Ñ', '&#xFA;' -> 'ú').
    3. Remueve tildes de vocales conservando la letra Ñ / ñ.
    """
    if not texto:
        return None

    texto_limpio = html.unescape(texto.replace("&&#", "&#")).strip()

    nfkd = unicodedata.normalize('NFD', texto_limpio)
    resultado = "".join(
        c for c in nfkd 
        if c == '\u0303' or unicodedata.category(c) != 'Mn'
    )

    # Recomponer texto a su forma normal (Form C)
    return unicodedata.normalize('NFC', resultado).strip()


def procesar_y_guardar_respuesta(html_text, id_peticion, dni, id_dni):
    try:
        soup = BeautifulSoup(html_text, 'html.parser')
        
        tabla = soup.find('div', class_='table-header-fixed')
        if not tabla:
            insertar_respuesta_nula(id_peticion, dni, id_dni)
            return True

        fila = tabla.find('tbody').find('tr')
        if not fila:
            insertar_respuesta_nula(id_peticion, dni, id_dni)
            return True

        celdas = fila.find_all('td')
        if len(celdas) < 12:
            insertar_respuesta_nula(id_peticion, dni, id_dni)
            return True

        # Documento
        doc_raw = celdas[0].text.replace("DNI -", "").strip()
        documento = limpiar_texto(doc_raw)

        # Campos de texto limpios (sin tildes y con Ñ respetada)
        paterno         = limpiar_texto(celdas[1].text)
        materno         = limpiar_texto(celdas[2].text)
        nombres         = limpiar_texto(celdas[3].text)
        cuspp           = limpiar_texto(celdas[4].text)
        devengue        = limpiar_texto(celdas[5].text)
        pension         = limpiar_texto(celdas[6].text)
        ultimo_devengue = limpiar_texto(celdas[7].text)
        motivo_salida   = limpiar_texto(celdas[8].text)
        afp             = limpiar_texto(celdas[9].text)
        comision        = limpiar_texto(celdas[10].text)
        porcentaje      = limpiar_texto(celdas[11].text)

        print(f"💾 Guardando en base de datos para DNI {documento}...")

        with obtener_conexion() as conn:
            cursor = conn.cursor()
            cursor.execute("EXEC SP_MASIVO_INSERTAR_RESPUESTA_AFP ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?", (
                id_peticion,
                vacio_a_null(documento),
                vacio_a_null(paterno),
                vacio_a_null(materno),
                vacio_a_null(nombres),
                vacio_a_null(cuspp),
                vacio_a_null(devengue),
                vacio_a_null(pension),
                vacio_a_null(ultimo_devengue),
                vacio_a_null(motivo_salida),
                vacio_a_null(afp),
                vacio_a_null(comision),
                vacio_a_null(porcentaje),
                id_dni
            ))
            conn.commit()

        print("✅ Registro guardado correctamente.\n")
        return True

    except Exception as e:
        mensaje_error = f"{datetime.now()} - ID: {id_peticion} - DNI: {dni} - ERROR: {str(e)}\n"
        print(f"❌ {mensaje_error.strip()}")

        with open("errores_afp.log", "a", encoding="utf-8") as f:
            f.write(mensaje_error)

        return False


def consultar_afiliado_masivo(dni, session):
    for intento in range(1, INTENTOS_CONSULTA + 1):
        try:
            return _consultar_afiliado_una_vez(dni, session)
        except requests.exceptions.Timeout as e:
            mensaje = (
                f"{datetime.now()} - DNI: {dni} - AFPnet agotó el tiempo de espera "
                f"(intento {intento}/{INTENTOS_CONSULTA}): {e}"
            )
            print(mensaje)
            with open("errores_afp.log", "a", encoding="utf-8") as log:
                log.write(mensaje + "\n")
    return "TIMEOUT"


def _consultar_afiliado_una_vez(dni, session):

    session.get("https://www.afpnet.com.pe/Sistema", headers=HEADERS, timeout=TIMEOUT_AFP)
    res = session.get(URL_CONSULTA, headers=HEADERS, timeout=TIMEOUT_AFP)
    
    # ✅ Corregido a lxml_html para evitar el conflicto con el módulo html estándar
    doc = lxml_html.fromstring(res.text)

    try:
        token = doc.xpath('//input[@name="__RequestVerificationToken"]')[0].get("value")
    except IndexError:
        print("❌ No se encontró el token CSRF.")
        return "RELOGIN"

    data = {
        "TipoFiltro": "D",
        "TipoDocumento": 0,
        "NumeroDocumento": dni,
        "pageNumber": 0,
        "ActualGuid": "",
        "__RequestVerificationToken": token
    }

    headers_post = {
        **HEADERS,
        "X-Requested-With": "XMLHttpRequest",
        "Referer": URL_CONSULTA
    }

    r = session.post(URL_POST, headers=headers_post, data=data, timeout=TIMEOUT_AFP)

    if r.status_code == 200:
        return r.text
    else:
        return None
