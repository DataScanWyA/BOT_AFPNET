from multiprocessing import Process, Manager
from config import USUARIOS_LOGIN
from main import iniciar_bot

def lanzar_bot(usuario_login, bot_index, shared_data):
    iniciar_bot(usuario_login, bot_index, shared_data)

if __name__ == "__main__":
    manager = Manager()
    shared_data = manager.dict()
    shared_data["id_peticion"] = None
    shared_data["procesados"] = manager.dict()

    procesos = []
    for idx, usuario in enumerate(USUARIOS_LOGIN):
        p = Process(target=lanzar_bot, args=(usuario, idx, shared_data))
        p.start()
        procesos.append(p)

    for p in procesos:
        p.join()
