import os
import json
from datetime import datetime

import jwt
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient


# --- Configurações gerais ---
JWT_SECRET = "my_secret_distributed_key"
JWT_ALGO = "HS256"
DB_CONN_STR = os.getenv("MONGO_URL", "mongodb://localhost:27017/chat_database")

# --- Conexão com o banco ---
mongo_client = MongoClient(DB_CONN_STR)
chat_db = mongo_client.get_database()
msg_store = chat_db["messages"]

# Aliases mantidos para compatibilidade com os testes existentes
client = mongo_client
db = chat_db
messages_collection = msg_store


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
        "recipient": record["recipient"],
        "content": record["content"],
        "timestamp": record["timestamp"].isoformat(),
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

    @property
    def active_connections(self):
        return self.pool


manager = ConnectionManager()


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


# --- Endpoint WebSocket ---
@chat_app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query(...)):
    try:
        current = await get_current_user(token)
    except:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, current)

    try:
        while True:
            raw = await websocket.receive_text()
            parsed = json.loads(raw)
            target = parsed.get("to")
            body = parsed.get("msg")

            if target and body:
                entry = {
                    "sender": current,
                    "recipient": target,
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
    except Exception as err:
        print(f"Error: {err}")
        manager.disconnect(current)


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


# --- Lista de contatos ---
@chat_app.get("/contacts")
def get_contacts(token: str = Query(...)):
    try:
        me = _extract_user(token)

        outgoing_to = msg_store.distinct("recipient", {"sender": me})
        incoming_from = msg_store.distinct("sender", {"recipient": me})

        contact_list = list(set(outgoing_to + incoming_from))
        if me in contact_list:
            contact_list.remove(me)

        return contact_list
    except Exception as err:
        print(f"Contacts Error: {err}")
        return []


if __name__ == "__main__":
    uvicorn.run(chat_app, host="0.0.0.0", port=8001)