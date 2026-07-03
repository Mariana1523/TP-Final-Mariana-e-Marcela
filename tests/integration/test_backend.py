import os
import json
import uuid
import asyncio

import pytest
import httpx
import websockets

AUTH_URL = os.getenv("AUTH_URL", "http://auth-service:8000")
CHAT_HTTP_URL = os.getenv("CHAT_URL_HTTP", "http://chat-service:8001")

CHAT_WS_URL = os.getenv("CHAT_URL_WS", "ws://chat-service:8001").replace("http", "ws") + "/ws"


@pytest.mark.asyncio
async def test_full_chat_flow():
    """
    Cenário:
    1. Registrar Usuária A (Mariana) e Usuária B (Marcela) no Auth Service.
    2. Logar com ambas para obter Tokens JWT.
    3. Mariana e Marcela conectam no WebSocket do Chat Service.
    4. Mariana envia mensagem para Marcela.
    5. Marcela recebe a mensagem.
    6. Verificar se a mensagem foi salva no histórico via API.
    """

    # Gerar usuárias com sufixo único por execução
    run_id = str(uuid.uuid4())[:8]
    user_a = f"mariana_{run_id}"
    user_b = f"marcela_{run_id}"
    password = "secure_password"

    async with httpx.AsyncClient() as client:
        print(f"\n[1] Registrando usuárias: {user_a} e {user_b}")
        resp_a = await client.post(f"{AUTH_URL}/register", json={"username": user_a, "password": password})
        assert resp_a.status_code == 201

        resp_b = await client.post(f"{AUTH_URL}/register", json={"username": user_b, "password": password})
        assert resp_b.status_code == 201

        print("[2] Realizando Login...")
        login_a = await client.post(f"{AUTH_URL}/login", json={"username": user_a, "password": password})
        assert login_a.status_code == 200
        token_a = login_a.json()["access_token"]

        login_b = await client.post(f"{AUTH_URL}/login", json={"username": user_b, "password": password})
        assert login_b.status_code == 200
        token_b = login_b.json()["access_token"]

    print("[3] Conectando aos WebSockets...")

    async with websockets.connect(f"{CHAT_WS_URL}?token={token_a}") as ws_a, \
               websockets.connect(f"{CHAT_WS_URL}?token={token_b}") as ws_b:

        msg_content = f"Olá Marcela, este é o teste de integração {run_id}"

        print(f"[4] Mariana enviando mensagem: '{msg_content}'")
        payload = {
            "to": user_b,
            "msg": msg_content
        }
        await ws_a.send(json.dumps(payload))

        print("[5] Aguardando Marcela receber...")
        received_msg_json = await ws_b.recv()
        received_data = json.loads(received_msg_json)

        assert received_data["from"] == user_a
        assert received_data["msg"] == msg_content
        print(" -> Marcela recebeu com sucesso!")

    print("[6] Verificando histórico via API...")
    async with httpx.AsyncClient() as client:
        history_resp = await client.get(
            f"{CHAT_HTTP_URL}/history/{user_b}",
            params={"token": token_a}
        )
        assert history_resp.status_code == 200
        history_data = history_resp.json()

        found = False
        for msg in history_data:
            if msg["content"] == msg_content and msg["sender"] == user_a:
                found = True
                break

        assert found is True, "A mensagem não foi encontrada no histórico persistido (MongoDB)"
        print(" -> Mensagem encontrada no MongoDB via API de histórico.")

@pytest.mark.asyncio
async def test_group_chat_flow():
    """
    Cenário de GRUPO:
    1. Registrar/logar três usuárias (dona + 2 membros).
    2. Dona cria um grupo com as três.
    3. Os três membros conectam no WebSocket.
    4. Dona envia mensagem para o grupo.
    5. Os outros dois membros recebem a mensagem do grupo.
    6. Histórico do grupo via API contém a mensagem.
    """
    run_id = str(uuid.uuid4())[:8]
    owner = f"owner_{run_id}"
    m1 = f"member1_{run_id}"
    m2 = f"member2_{run_id}"
    password = "secure_password"
    group_name = f"grupo_{run_id}"

    async with httpx.AsyncClient() as client:
        for u in (owner, m1, m2):
            r = await client.post(f"{AUTH_URL}/register", json={"username": u, "password": password})
            assert r.status_code == 201

        tokens = {}
        for u in (owner, m1, m2):
            lr = await client.post(f"{AUTH_URL}/login", json={"username": u, "password": password})
            assert lr.status_code == 200
            tokens[u] = lr.json()["access_token"]

        # Dona cria o grupo com os três membros.
        cr = await client.post(
            f"{CHAT_HTTP_URL}/groups",
            params={"token": tokens[owner]},
            json={"name": group_name, "members": [m1, m2]},
        )
        assert cr.status_code == 201
        created = cr.json()
        assert created["name"] == group_name
        assert created["owner"] == owner
        assert set(created["members"]) == {owner, m1, m2}

    # Conecta os três no WS.
    async with websockets.connect(f"{CHAT_WS_URL}?token={tokens[owner]}") as ws_owner, \
               websockets.connect(f"{CHAT_WS_URL}?token={tokens[m1]}") as ws_m1, \
               websockets.connect(f"{CHAT_WS_URL}?token={tokens[m2]}") as ws_m2:

        # Drena snapshots de presença iniciais (não são mensagens de chat).
        async def drain_presence(ws):
            try:
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.4)
                    data = json.loads(raw)
                    if data.get("type") not in ("presence", "presence_snapshot"):
                        return data
            except asyncio.TimeoutError:
                return None

        await drain_presence(ws_m1)
        await drain_presence(ws_m2)

        msg_content = f"Mensagem de grupo {run_id}"
        await ws_owner.send(json.dumps({"group": group_name, "msg": msg_content}))

        # m1 e m2 devem receber.
        got_m1 = await drain_presence(ws_m1)
        got_m2 = await drain_presence(ws_m2)

        assert got_m1 is not None and got_m1["group"] == group_name and got_m1["msg"] == msg_content
        assert got_m2 is not None and got_m2["group"] == group_name and got_m2["msg"] == msg_content

    # Histórico do grupo via API.
    async with httpx.AsyncClient() as client:
        hr = await client.get(
            f"{CHAT_HTTP_URL}/group_history/{group_name}",
            params={"token": tokens[m1]},
        )
        assert hr.status_code == 200
        assert any(m["content"] == msg_content and m["group"] == group_name for m in hr.json())


@pytest.mark.asyncio
async def test_presence_online_status():
    """
    Presença:
    1. A e B trocam uma mensagem (viram contatos).
    2. Com B conectada no WS, /contacts de A marca B como online.
    3. Após B desconectar, /contacts de A marca B como offline.
    """
    run_id = str(uuid.uuid4())[:8]
    a = f"presa_{run_id}"
    b = f"presb_{run_id}"
    password = "secure_password"

    async with httpx.AsyncClient() as client:
        for u in (a, b):
            r = await client.post(f"{AUTH_URL}/register", json={"username": u, "password": password})
            assert r.status_code == 201
        ta = (await client.post(f"{AUTH_URL}/login", json={"username": a, "password": password})).json()["access_token"]
        tb = (await client.post(f"{AUTH_URL}/login", json={"username": b, "password": password})).json()["access_token"]

    # A manda uma mensagem para B para criar o vínculo de contato.
    async with websockets.connect(f"{CHAT_WS_URL}?token={ta}") as ws_a:
        await ws_a.send(json.dumps({"to": b, "msg": f"oi {run_id}"}))
        await asyncio.sleep(0.3)

    # B conecta: deve aparecer online para A.
    async with websockets.connect(f"{CHAT_WS_URL}?token={tb}"):
        await asyncio.sleep(0.3)
        async with httpx.AsyncClient() as client:
            cr = await client.get(f"{CHAT_HTTP_URL}/contacts", params={"token": ta})
            assert cr.status_code == 200
            contacts = {c["username"]: c["online"] for c in cr.json()}
            assert contacts.get(b) is True

    # B desconectou: agora offline.
    await asyncio.sleep(0.3)
    async with httpx.AsyncClient() as client:
        cr = await client.get(f"{CHAT_HTTP_URL}/contacts", params={"token": ta})
        contacts = {c["username"]: c["online"] for c in cr.json()}
        assert contacts.get(b) is False
