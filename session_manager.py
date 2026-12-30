import requests
import pytesseract
from PIL import Image, ImageFilter
from io import BytesIO
from html import unescape
from urllib.parse import unquote
from collections import Counter
import pickle
import os
import re
import base64
import time
from datetime import datetime
from bs4 import BeautifulSoup
from lxml import html
from config import *

# --- Captcha -------------------------------------------------------------
# El captcha del portal AFP son 6 caracteres alfanumericos (antes 4).
LONGITUD_CAPTCHA = 6
# Ventanas horizontales (en pixeles sobre una imagen de 280 px de ancho) donde cae cada caracter.
# Se escalan proporcionalmente si el servidor entrega otro tamano de imagen.
ANCHO_REF_CAPTCHA = 280
SLOTS_CAPTCHA = [(8, 44), (54, 90), (98, 134), (142, 182), (186, 226), (234, 272)]
# Umbrales de binarizacion usados para leer cada caracter (se prueban varios y se vota).
UMBRALES_CAPTCHA = (90, 120)
UMBRALES_ALT_CAPTCHA = (70, 50)
PSMS_CAPTCHA = (10, 8)
CHAR_WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

global_cookies_store = {}
session = requests.Session()
session.headers.update(HEADERS)
TIMEOUT_AFP = (10, 30)  # conexión, lectura (segundos)

def guardar_cookies(usuario, session):
    global global_cookies_store
    global_cookies_store[usuario] = session.cookies


def cargar_cookies(usuario, session):
    global global_cookies_store
    if usuario in global_cookies_store:
        session.cookies.update(global_cookies_store[usuario])
        print(f"✅ Cookies cargadas desde memoria para {usuario}.")
        return True
    return False

def sesion_activa(session):
    try:
        res = session.get(URL_INTERNA, timeout=TIMEOUT_AFP)
        return "Cerrar Sesión" in res.text
    except requests.exceptions.Timeout:
        print("Tiempo de espera agotado al comprobar la sesión de AFPnet.")
        return False
    except:
        return False
def _normalizar_captcha(texto):
    """Deja solo caracteres alfanumericos en mayusculas."""
    return re.sub(r"[^A-Z0-9]", "", (texto or "").upper())


def _ocr(imagen, psm):
    """Ejecuta tesseract sobre una imagen y normaliza el resultado."""
    config = f"--psm {psm} -c tessedit_char_whitelist={CHAR_WHITELIST}"
    try:
        return _normalizar_captcha(pytesseract.image_to_string(imagen, config=config))
    except Exception:
        return ""


def _binarizar(gris, umbral):
    """Convierte a binario: 255 = tinta (oscuro), 0 = fondo."""
    return gris.point(lambda p: 0 if p < umbral else 255, "L")


def _recorte_tinta(mascara, min_pix=2):
    """Recorta la mascara a la zona con tinta (descarta pixeles sueltos de ruido)."""
    ancho, alto = mascara.size
    pixeles = mascara.load()
    columnas = [x for x in range(ancho) if sum(1 for y in range(alto) if pixeles[x, y] < 128) >= min_pix]
    filas = [y for y in range(alto) if sum(1 for x in range(ancho) if pixeles[x, y] < 128) >= min_pix]
    if not columnas or not filas:
        return None
    return mascara.crop((columnas[0], filas[0], columnas[-1] + 1, filas[-1] + 1))


def _preparar_celda(mascara, alto=48):
    """Escala la celda a un alto fijo y la centra sobre fondo blanco."""
    escala = alto / mascara.height
    escalado = mascara.resize((max(4, int(mascara.width * escala)), alto), Image.LANCZOS)
    margen = max(10, alto // 4)
    lienzo = Image.new("L", (escalado.width + 2 * margen, alto + 2 * margen), 255)
    lienzo.paste(escalado, (margen, margen))
    return lienzo


def _ocr_celda(gris, x0, x1):
    """OCR de un caracter: varias mascaras y varios psm, se gana por votacion."""
    votos = []
    region = gris.crop((x0, 0, x1, gris.height))
    for umbral in UMBRALES_CAPTCHA:
        recorte = _recorte_tinta(_binarizar(region, umbral))
        if recorte is None:
            continue
        lienzo = _preparar_celda(recorte)
        for psm in PSMS_CAPTCHA:
            texto = _ocr(lienzo, psm)
            if texto:
                votos.append(texto[0])
    if not votos:
        # Caracter muy claro: se reintenta con umbrales mas permisivos.
        for umbral in UMBRALES_ALT_CAPTCHA:
            recorte = _recorte_tinta(_binarizar(region, umbral), min_pix=1)
            if recorte is None:
                continue
            lienzo = _preparar_celda(recorte)
            for psm in PSMS_CAPTCHA:
                texto = _ocr(lienzo, psm)
                if texto:
                    votos.append(texto[0])
            if votos:
                break
    if not votos:
        return "", votos
    return Counter(votos).most_common(1)[0][0], votos


def resolver_captcha_tesseract(img_base64):
    """Resuelve el captcha de 6 caracteres segmentando la imagen en 6 celdas."""
    try:
        datos = unquote(unescape((img_base64 or "").strip()))
        imagen = Image.open(BytesIO(base64.b64decode(datos))).convert("L")
        # El captcha trae lineas horizontales de interferencia: el filtro mediana las borra.
        gris = imagen.filter(ImageFilter.MedianFilter(3))

        escala = imagen.width / ANCHO_REF_CAPTCHA
        slots = [(int(a * escala), int(b * escala)) for a, b in SLOTS_CAPTCHA]

        caracteres = []
        for x0, x1 in slots:
            caracter, _ = _ocr_celda(gris, x0, x1)
            caracteres.append(caracter)

        if len(caracteres) == LONGITUD_CAPTCHA and all(caracteres):
            return "".join(caracteres)

        # Respaldo: OCR de la linea completa (o de las celdas vacias).
        lineas = []
        for psm in (7, 8, 13):
            texto = _ocr(gris, psm)
            if len(texto) == LONGITUD_CAPTCHA:
                return texto
            if texto:
                lineas.append(texto)
        for texto in lineas:
            if len(texto) == len(caracteres):
                return "".join(c if c else texto[i] for i, c in enumerate(caracteres))

        return None
    except Exception as e:
        print(f"❌ Error resolviendo captcha: {e}")
        return None

def login(usuario_login):
    session = requests.Session()
    session.headers.update(HEADERS)
    max_intentos = 30
    intento = 0

    def reintentar_por_conexion(etapa, error):
        mensaje = (
            f"{datetime.now().isoformat(timespec='seconds')} - "
            f"Sin conexión con AFPnet durante {etapa} de "
            f"{usuario_login['NombreUsuario']}: {error}. "
            "Reintentando en 2 segundos."
        )
        print(mensaje)
        try:
            with open("errores_afp.log", "a", encoding="utf-8") as log:
                log.write(mensaje + "\n")
        except OSError as log_error:
            print(f"No se pudo escribir en errores_afp.log: {log_error}")
        time.sleep(2)

    while intento < max_intentos:
        try:
            response = session.get(URL_LOGIN, timeout=TIMEOUT_AFP)
        except requests.exceptions.Timeout:
            print(f"Tiempo de espera agotado al abrir el login de {usuario_login['NombreUsuario']}.")
            intento += 1
            continue
        except requests.exceptions.ConnectionError as e:
            reintentar_por_conexion("abrir login", e)
            continue

        if response.status_code != 200:
            return None

        doc = html.fromstring(response.text)
        try:
            token = doc.xpath('//input[@name="__RequestVerificationToken"]')[0].get("value")
        except IndexError:
            print("❌ No se encontró el token CSRF.")
            return None

        soup = BeautifulSoup(response.text, "html.parser")
        captcha_tag = soup.find("input", {"name": "CaptchaValidate"})
        captcha_img_tag = soup.find("img", {"id": "CaptchaImg"})

        if not captcha_tag or not captcha_img_tag:
            print("❌ No se encontró captcha.")
            return None

        captcha_validate = captcha_tag["value"]
        src = captcha_img_tag["src"] or ""
        img_base64 = src.split(",", 1)[1] if "," in src else ""
        captcha_text = resolver_captcha_tesseract(img_base64)

        if not captcha_text:
            intento += 1
            continue

        data = {
            **usuario_login,
            "Captcha": captcha_text,
            "CaptchaValidate": captcha_validate,
            "Fantasma": "",
            "__RequestVerificationToken": token
        }

        try:
            r = session.post(URL_LOGIN, data=data, headers=HEADERS, timeout=TIMEOUT_AFP)
        except requests.exceptions.Timeout:
            print(f"Tiempo de espera agotado al enviar el login de {usuario_login['NombreUsuario']}.")
            intento += 1
            continue
        except requests.exceptions.ConnectionError as e:
            reintentar_por_conexion("enviar login", e)
            continue
        if r.status_code == 200 and "Cerrar Sesión" in r.text:
            print(f"✅ Login exitoso para {usuario_login['NombreUsuario']}.")
            guardar_cookies(usuario_login['NombreUsuario'], session)
            return session

        else:
            if "Credenciales ingresadas inválidas" in r.text:
                print(f"🔑 Captcha correcto para {usuario_login['NombreUsuario']}, credenciales incorrectas.")
            else:
                print(f"⚠️ Captcha incorrecto '{captcha_text}' (status {r.status_code}). Reintentando...")
            intento += 1

    print(f"❌ Se alcanzó el número máximo de intentos para {usuario_login['NombreUsuario']}.")
    return None
