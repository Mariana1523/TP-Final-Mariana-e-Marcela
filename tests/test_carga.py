import os
import json
import time
import uuid
import asyncio
import statistics

import pytest
import httpx
import websockets


AUTH_URL = os.getenv("AUTH_URL", "http://auth-service:8000")
CHAT_HTTP_URL = os.getenv("CHAT_URL_HTTP", "http://chat-service:8001")
CHAT_WS_URL = os.getenv("CHAT_URL_WS", "ws://chat-service:8001").replace("http", "ws") + "/ws"

NUM_USERS = max(10, int(os.getenv("LOAD_USERS", "10")))
MSGS_PER_USER = int(os.getenv("LOAD_MSGS", "5"))
RECV_TIMEOUT = float(os.getenv("LOAD_RECV_TO", "10.0"))
PASSWORD = "secure_password"


async def _register(client: httpx.AsyncClient, username: str) -> None:
    resp = await client.post(
        f"{AUTH_URL}/register", json={"username": username, "password": PASSWORD}
    )
    assert resp.status_code == 201, f"Falha ao registrar {username}: {resp.text}"


async def _login(client: httpx.AsyncClient, username: str) -> str:
    resp = await client.post(
        f"{AUTH_URL}/login", json={"username": username, "password": PASSWORD}
    )
    assert resp.status_code == 200, f"Falha no login de {username}: {resp.text}"
    return resp.json()["access_token"]


def _is_chat_message(data: dict) -> bool:
    if data.get("type") in ("presence", "presence_snapshot", "group_update"):
        return False
    if data.get("from") == "Me":
        return False
    return "from" in data and "msg" in data


@pytest.mark.asyncio
async def test_concurrent_login_and_messaging():
    run_id = uuid.uuid4().hex[:8]
    users = [f"load_{run_id}_{i:02d}" for i in range(NUM_USERS)]

    print(
        f"\n[CARGA] {NUM_USERS} usuários simultâneos | "
        f"{MSGS_PER_USER} msgs/usuário | run={run_id}"
    )

    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=30.0) as client:
        await asyncio.gather(*(_register(client, u) for u in users))
        print(f"[1] Registro concorrente de {NUM_USERS} usuários: "
              f"{time.perf_counter() - t0:.2f}s")

        t1 = time.perf_counter()
        tokens = await asyncio.gather(*(_login(client, u) for u in users))
        print(f"[2] Login concorrente de {NUM_USERS} usuários: "
              f"{time.perf_counter() - t1:.2f}s")

    token_of = dict(zip(users, tokens))
    recipient_of = {users[i]: users[(i + 1) % NUM_USERS] for i in range(NUM_USERS)}

    connections: dict = {}
    received: dict = {u: [] for u in users}
    send_times: dict = {}
    latencies: list = []

    t2 = time.perf_counter()

    async def _open(u: str):
        ws = await websockets.connect(f"{CHAT_WS_URL}?token={token_of[u]}")
        connections[u] = ws

    await asyncio.gather(*(_open(u) for u in users))
    print(f"[3] {NUM_USERS} conexões WebSocket simultâneas abertas: "
          f"{time.perf_counter() - t2:.2f}s")

    expected_per_user = MSGS_PER_USER
    total_expected = NUM_USERS * expected_per_user

    async def consumer(u: str):
        ws = connections[u]
        while len(received[u]) < expected_per_user:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=RECV_TIMEOUT)
            except asyncio.TimeoutError:
                break
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not _is_chat_message(data):
                continue

            now = time.perf_counter()
            received[u].append(data)

            msg = data.get("msg", "")
            marker = msg.rsplit("::", 1)[-1] if "::" in msg else None
            if marker and marker in send_times:
                latencies.append(now - send_times[marker])

    async def producer(u: str):
        ws = connections[u]
        target = recipient_of[u]
        for k in range(MSGS_PER_USER):
            marker = f"{u}-{k}-{uuid.uuid4().hex[:6]}"
            content = f"[{u}->{target}] carga {run_id} #{k} ::{marker}"
            send_times[marker] = time.perf_counter()
            await ws.send(json.dumps({"to": target, "msg": content}))
            await asyncio.sleep(0.01)

    t3 = time.perf_counter()
    consumers = [asyncio.create_task(consumer(u)) for u in users]
    await asyncio.gather(*(producer(u) for u in users))
    await asyncio.gather(*consumers)
    elapsed = time.perf_counter() - t3

    await asyncio.gather(*(ws.close() for ws in connections.values()))

    total_received = sum(len(v) for v in received.values())
    delivery_rate = total_received / total_expected if total_expected else 0.0
    throughput = total_received / elapsed if elapsed > 0 else 0.0

    print("\n===== MÉTRICAS DE CARGA =====")
    print(f"Usuários simultâneos ....... {NUM_USERS}")
    print(f"Mensagens esperadas ........ {total_expected}")
    print(f"Mensagens entregues (WS) ... {total_received}")
    print(f"Taxa de entrega ............ {delivery_rate * 100:.1f}%")
    print(f"Tempo de troca ............. {elapsed:.2f}s")
    print(f"Vazão ...................... {throughput:.1f} msg/s")
    if latencies:
        idx = max(0, int(len(latencies) * 0.95) - 1)
        p95 = sorted(latencies)[idx]
        print(f"Latência média ............. {statistics.mean(latencies) * 1000:.1f} ms")
        print(f"Latência p95 ............... {p95 * 1000:.1f} ms")
        print(f"Latência máx ............... {max(latencies) * 1000:.1f} ms")
    print("=============================\n")

    assert delivery_rate >= 0.90, (
        f"Taxa de entrega em tempo real muito baixa: {delivery_rate * 100:.1f}% "
        f"({total_received}/{total_expected})"
    )

    async with httpx.AsyncClient(timeout=30.0) as client:
        async def check_history(u: str) -> bool:
            target = recipient_of[u]
            resp = await client.get(
                f"{CHAT_HTTP_URL}/history/{target}", params={"token": token_of[u]}
            )
            if resp.status_code != 200:
                return False
            mine = [m for m in resp.json() if m["sender"] == u]
            return len(mine) >= MSGS_PER_USER

        sample = users[: min(5, NUM_USERS)]
        results = await asyncio.gather(*(check_history(u) for u in sample))

    assert all(results), (
        "Nem todas as mensagens de carga foram persistidas no MongoDB "
        f"(amostra: {sample})"
    )
    print(f"[6] Persistência confirmada no MongoDB para {len(sample)} remetentes.")


@pytest.mark.asyncio
async def test_concurrent_login_burst():
    run_id = uuid.uuid4().hex[:8]
    users = [f"burst_{run_id}_{i:02d}" for i in range(NUM_USERS)]

    async with httpx.AsyncClient(timeout=30.0) as client:
        t0 = time.perf_counter()
        await asyncio.gather(*(_register(client, u) for u in users))
        reg_dt = time.perf_counter() - t0

        t1 = time.perf_counter()
        tokens = await asyncio.gather(*(_login(client, u) for u in users))
        login_dt = time.perf_counter() - t1

    assert all(isinstance(t, str) and t for t in tokens)
    print(
        f"\n[BURST] {NUM_USERS} usuários | registro {reg_dt:.2f}s | "
        f"login {login_dt:.2f}s | todos os tokens OK"
    )
