import os
import json
from datetime import datetime

import jwt
import uvicorn
from bson import ObjectId
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, HTTPException, Body
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient


# --- Configurações gerais ---
JWT_SECRET = os.getenv("JWT_SECRET", "my_secret_distributed_key")
JWT_ALGO = "HS256"
DB_CONN_STR = os.getenv("MONGO_URL", "mongodb://localhost:27017/chat_database")

# --- Conexão com o banco ---
mongo_client = MongoClient(DB_CONN_STR)
chat_db = mongo_client.get_database()
msg_store = chat_db["messages"]
group_store = chat_db["groups"]

# Aliases mantidos para compatibilidade com os testes existentes
client = mongo_client
db = chat_db
messages_collection = msg_store
groups_collection = group_store


# --- Instância da aplicação ---
chat_app = FastAPI(title="Chat Service")

chat_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app = chat_app  # alias


# --- Serialização de mensagem ---
def format_message(record) -> dict:
    return {
        "id": str(record["_id"]),
        "sender": record["sender"],
        "recipient": record.get("recipient"),
        "group": record.get("group"),
        "content": record["content"],
        "timestamp": record["timestamp"].isoformat(),
    }


# --- Serialização de grupo ---
def format_group(record) -> dict:
    return {
        "id": str(record["_id"]),
        "name": record["name"],
        "owner": record["owner"],
        "members": record.get("members", []),
    }


# --- Gerenciador de conexões WebSocket ---
class ConnectionManager:
    def __init__(self):
        self.pool: dict[str, WebSocket] = {}

    async def connect(self, ws: WebSocket, user: str):
        await ws.accept()
        self.pool[user] = ws

    def disconnect(self, user: str):
        if user in self.pool:
            del self.pool[user]

    async def send_personal_message(self, payload: str, target: str):
        if target in self.pool:
            await self.pool[target].send_text(payload)

    async def broadcast(self, payload: str):
        # Envia para todos os usuários conectados.
        for ws in list(self.pool.values()):
            try:
                await ws.send_text(payload)
            except Exception:
                pass

    @property
    def active_connections(self):
        return self.pool


manager = ConnectionManager()


# --- Helpers de presença (online/offline) ---
def is_online(user: str) -> bool:
    return user in manager.active_connections


async def broadcast_presence(user: str, online: bool):
    payload = json.dumps({"type": "presence", "user": user, "online": online})
    await manager.broadcast(payload)


async def notify_group_update(usernames, group_name: str, event: str):
    """Avisa os membros (que estiverem online) que a lista de grupos mudou,
    para que o cliente recarregue os grupos automaticamente."""
    payload = json.dumps({
        "type": "group_update",
        "event": event,          # "added" | "removed" | "created"
        "group": group_name,
    })
    for user in usernames:
        await manager.send_personal_message(payload, user)


# --- Validação de token / usuário atual ---
def _extract_user(raw_token: str):
    decoded = jwt.decode(raw_token, JWT_SECRET, algorithms=[JWT_ALGO])
    return decoded.get("sub")


async def get_current_user(token: str = Query(...)):
    try:
        who = _extract_user(token)
        if who is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return who
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Could not validate credentials")


def _require_user(token: str):
    """Versão síncrona para endpoints REST. Lança HTTPException se inválido."""
    try:
        who = _extract_user(token)
        if who is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return who
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Could not validate credentials")


# --- Helpers de grupo ---
def _get_group_by_name(name: str):
    return group_store.find_one({"name": name})


def _is_member(group, user: str) -> bool:
    return group is not None and user in group.get("members", [])


# --- Endpoint WebSocket ---
@chat_app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query(...)):
    try:
        current = await get_current_user(token)
    except:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, current)

    # Avisa todo mundo que este usuário ficou online e
    # informa este usuário sobre quem já está online.
    await broadcast_presence(current, True)
    try:
        snapshot = [u for u in manager.active_connections.keys() if u != current]
        await websocket.send_text(
            json.dumps({"type": "presence_snapshot", "online": snapshot})
        )
    except Exception:
        pass

    try:
        while True:
            raw = await websocket.receive_text()
            parsed = json.loads(raw)
            target = parsed.get("to")
            body = parsed.get("msg")
            group_name = parsed.get("group")

            if group_name and body:
                # --- Mensagem de grupo ---
                group = _get_group_by_name(group_name)
                if not _is_member(group, current):
                    # Não é membro: ignora silenciosamente.
                    continue

                entry = {
                    "sender": current,
                    "recipient": None,
                    "group": group_name,
                    "content": body,
                    "timestamp": datetime.utcnow(),
                }
                msg_store.insert_one(entry)

                # Entrega para cada membro conectado (menos o próprio remetente).
                outgoing = json.dumps(
                    {"from": current, "group": group_name, "msg": body}
                )
                for member in group.get("members", []):
                    if member != current:
                        await manager.send_personal_message(outgoing, member)

                # Eco para o remetente.
                await websocket.send_text(
                    json.dumps(
                        {"from": "Me", "group": group_name, "msg": body}
                    )
                )

            elif target and body:
                # --- Mensagem direta (1-para-1) ---
                entry = {
                    "sender": current,
                    "recipient": target,
                    "group": None,
                    "content": body,
                    "timestamp": datetime.utcnow(),
                }
                msg_store.insert_one(entry)

                outgoing = json.dumps({"from": current, "msg": body})
                await manager.send_personal_message(outgoing, target)

                await websocket.send_text(
                    json.dumps({"from": "Me", "to": target, "msg": body})
                )

    except WebSocketDisconnect:
        manager.disconnect(current)
        await broadcast_presence(current, False)
    except Exception as err:
        print(f"Error: {err}")
        manager.disconnect(current)
        await broadcast_presence(current, False)


# --- Histórico de conversa entre dois usuários ---
@chat_app.get("/history/{other_user}")
def get_history(other_user: str, token: str = Query(...)):
    me = _extract_user(token)

    filter_query = {
        "$or": [
            {"sender": me, "recipient": other_user},
            {"sender": other_user, "recipient": me},
        ]
    }

    found = msg_store.find(filter_query).sort("timestamp", 1)
    return [format_message(item) for item in found]


# --- Histórico de um grupo ---
@chat_app.get("/group_history/{group_name}")
def get_group_history(group_name: str, token: str = Query(...)):
    me = _require_user(token)

    group = _get_group_by_name(group_name)
    if not _is_member(group, me):
        raise HTTPException(status_code=403, detail="Not a member of this group")

    found = msg_store.find({"group": group_name}).sort("timestamp", 1)
    return [format_message(item) for item in found]


# --- Lista de contatos (com status online) ---
@chat_app.get("/contacts")
def get_contacts(token: str = Query(...)):
    try:
        me = _extract_user(token)

        outgoing_to = msg_store.distinct(
            "recipient", {"sender": me, "recipient": {"$ne": None}}
        )
        incoming_from = msg_store.distinct(
            "sender", {"recipient": me}
        )

        contact_list = list(set(outgoing_to + incoming_from))
        if me in contact_list:
            contact_list.remove(me)
        contact_list = [c for c in contact_list if c]

        return [
            {"username": name, "online": is_online(name)}
            for name in contact_list
        ]
    except Exception as err:
        print(f"Contacts Error: {err}")
        return []


# ===================== GRUPOS =====================

# --- Criar grupo ---
@chat_app.post("/groups", status_code=201)
async def create_group(token: str = Query(...), payload: dict = Body(...)):
    me = _require_user(token)

    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Group name is required")

    if _get_group_by_name(name):
        raise HTTPException(status_code=400, detail="Group name already exists")

    members = payload.get("members") or []
    # Normaliza: garante o dono na lista e remove duplicatas.
    member_set = {m for m in members if m}
    member_set.add(me)

    doc = {
        "name": name,
        "owner": me,
        "members": list(member_set),
    }
    result = group_store.insert_one(doc)
    doc["_id"] = result.inserted_id

    # Avisa os outros membros (online) para recarregarem a lista de grupos.
    others = [m for m in member_set if m != me]
    await notify_group_update(others, name, "created")

    return format_group(doc)


# --- Listar grupos do usuário ---
@chat_app.get("/groups")
def list_groups(token: str = Query(...)):
    me = _require_user(token)
    found = group_store.find({"members": me})
    return [format_group(g) for g in found]


# --- Adicionar membro ---
@chat_app.post("/groups/{group_name}/members")
async def add_member(group_name: str, token: str = Query(...), payload: dict = Body(...)):
    me = _require_user(token)

    group = _get_group_by_name(group_name)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    if group["owner"] != me:
        raise HTTPException(status_code=403, detail="Only the owner can add members")

    new_member = (payload.get("username") or "").strip()
    if not new_member:
        raise HTTPException(status_code=400, detail="username is required")

    group_store.update_one(
        {"_id": group["_id"]},
        {"$addToSet": {"members": new_member}},
    )

    # Avisa o novo membro (se estiver online) para recarregar seus grupos.
    await notify_group_update([new_member], group_name, "added")

    return format_group(_get_group_by_name(group_name))


# --- Remover membro ---
@chat_app.delete("/groups/{group_name}/members/{username}")
def remove_member(group_name: str, username: str, token: str = Query(...)):
    me = _require_user(token)

    group = _get_group_by_name(group_name)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    if group["owner"] != me:
        raise HTTPException(status_code=403, detail="Only the owner can remove members")
    if username == group["owner"]:
        raise HTTPException(status_code=400, detail="Owner cannot be removed; delete the group instead")

    group_store.update_one(
        {"_id": group["_id"]},
        {"$pull": {"members": username}},
    )
    return format_group(_get_group_by_name(group_name))


# --- Sair do grupo ---
@chat_app.post("/groups/{group_name}/leave")
def leave_group(group_name: str, token: str = Query(...)):
    me = _require_user(token)

    group = _get_group_by_name(group_name)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    if not _is_member(group, me):
        raise HTTPException(status_code=403, detail="Not a member of this group")

    if group["owner"] == me:
        # Dono saindo: remove o grupo inteiro.
        group_store.delete_one({"_id": group["_id"]})
        return {"status": "group_deleted", "name": group_name}

    group_store.update_one(
        {"_id": group["_id"]},
        {"$pull": {"members": me}},
    )
    return {"status": "left", "name": group_name}


if __name__ == "__main__":
    uvicorn.run(chat_app, host="0.0.0.0", port=8001)
