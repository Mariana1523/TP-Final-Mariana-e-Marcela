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

# ============================================================
# Testes de GRUPO e mensagens de grupo
# ============================================================

# Importa também a coleção de grupos e helpers (mock em memória).
with patch("pymongo.MongoClient", new=mongomock.MongoClient):
    from chat_service import (
        groups_collection as gstore,
        format_group,
        _is_member,
        _get_group_by_name,
    )


def test_format_group_structure():
    """format_group deve expor id, name, owner e members."""
    sample = {
        "_id": "507f1f77bcf86cd799439099",
        "name": "squad",
        "owner": "Mariana",
        "members": ["Mariana", "Marcela"],
    }
    out = format_group(sample)
    assert out["id"] == "507f1f77bcf86cd799439099"
    assert out["name"] == "squad"
    assert out["owner"] == "Mariana"
    assert set(out["members"]) == {"Mariana", "Marcela"}


def test_group_membership_helpers():
    """_is_member deve refletir corretamente a lista de membros."""
    gstore.delete_many({})
    gstore.insert_one({
        "name": "devs",
        "owner": "Mariana",
        "members": ["Mariana", "Marcela"],
    })

    group = _get_group_by_name("devs")
    assert group is not None
    assert _is_member(group, "Mariana") is True
    assert _is_member(group, "Marcela") is True
    assert _is_member(group, "Estranho") is False
    assert _is_member(None, "Qualquer") is False


def test_group_message_query_isolation():
    """Mensagens de grupo são recuperadas por 'group' e isoladas das diretas."""
    store.delete_many({})

    g1 = {"sender": "Mariana", "recipient": None, "group": "devs",
          "content": "oi grupo", "timestamp": datetime(2023, 1, 1)}
    g2 = {"sender": "Marcela", "recipient": None, "group": "devs",
          "content": "ola", "timestamp": datetime(2023, 1, 2)}
    other_group = {"sender": "Mariana", "recipient": None, "group": "outro",
                   "content": "nao aparece", "timestamp": datetime(2023, 1, 3)}
    direct = {"sender": "Mariana", "recipient": "Marcela", "group": None,
              "content": "msg direta", "timestamp": datetime(2023, 1, 4)}

    store.insert_many([g1, g2, other_group, direct])

    found = list(store.find({"group": "devs"}).sort("timestamp", 1))
    assert len(found) == 2
    assert found[0]["content"] == "oi grupo"
    assert found[1]["content"] == "ola"
    assert all(m["group"] == "devs" for m in found)


def test_add_and_remove_member_mutation():
    """Simula addToSet/pull como feito nos endpoints de membros."""
    gstore.delete_many({})
    gstore.insert_one({
        "name": "alpha",
        "owner": "Mariana",
        "members": ["Mariana"],
    })

    g = _get_group_by_name("alpha")
    gstore.update_one({"_id": g["_id"]}, {"$addToSet": {"members": "Marcela"}})
    g = _get_group_by_name("alpha")
    assert "Marcela" in g["members"]

    # addToSet não duplica
    gstore.update_one({"_id": g["_id"]}, {"$addToSet": {"members": "Marcela"}})
    g = _get_group_by_name("alpha")
    assert g["members"].count("Marcela") == 1

    # pull remove
    gstore.update_one({"_id": g["_id"]}, {"$pull": {"members": "Marcela"}})
    g = _get_group_by_name("alpha")
    assert "Marcela" not in g["members"]
