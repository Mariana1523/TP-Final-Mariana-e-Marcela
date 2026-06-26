import os
import sys
from datetime import datetime
from unittest.mock import patch

import pytest
import mongomock

# Garante que o módulo chat_service seja localizável a partir da pasta pai
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Substitui o cliente real do Mongo por um mock em memória durante o import
with patch("pymongo.MongoClient", new=mongomock.MongoClient):
    from chat_service import format_message, messages_collection as store


def test_format_message_structure():
    """Verifica se format_message monta o dicionário no formato esperado."""
    sample = {
        "_id": "507f1f77bcf86cd799439011",
        "sender": "Mariana",
        "recipient": "Marcela",
        "content": "Hello",
        "timestamp": datetime(2023, 1, 1, 12, 0, 0),
    }

    output = format_message(sample)

    assert output["id"] == "507f1f77bcf86cd799439011"
    assert output["sender"] == "Mariana"
    assert output["timestamp"] == "2023-01-01T12:00:00"


def test_message_persistence():
    """Garante que um documento inserido pode ser recuperado do banco mockado."""
    store.delete_many({})

    payload = {
        "sender": "user_a",
        "recipient": "user_b",
        "content": "Teste de persistência",
        "timestamp": datetime.utcnow(),
    }

    written = store.insert_one(payload)
    fetched = store.find_one({"_id": written.inserted_id})

    assert fetched is not None
    assert fetched["content"] == "Teste de persistência"
    assert fetched["sender"] == "user_a"


def test_get_history_logic():
    """Exercita a query de histórico entre dois usuários específicos."""
    store.delete_many({})

    a_to_b = {"sender": "Mariana", "recipient": "Marcela", "content": "Hi", "timestamp": datetime(2023, 1, 1)}
    b_to_a = {"sender": "Marcela", "recipient": "Mariana", "content": "Hello", "timestamp": datetime(2023, 1, 2)}
    unrelated = {"sender": "Mariana", "recipient": "Mari2", "content": "Ignored", "timestamp": datetime(2023, 1, 3)}

    store.insert_many([a_to_b, b_to_a, unrelated])

    me, peer = "Mariana", "Marcela"

    history_query = {
        "$or": [
            {"sender": me, "recipient": peer},
            {"sender": peer, "recipient": me},
        ]
    }

    ordered = list(store.find(history_query).sort("timestamp", 1))

    assert len(ordered) == 2
    assert ordered[0]["content"] == "Hi"
    assert ordered[1]["content"] == "Hello"
    assert all(item["recipient"] != "Mari2" for item in ordered)