import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from auth_service import app, Base, get_db, UserCreate

SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, 
    connect_args={"check_same_thread": False},
    poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def override_get_db():
    try:
        db = TestingSessionLocal()
        yield db
    finally:
        db.close()

app.dependency_overrides[get_db] = override_get_db

@pytest.fixture(scope="module")
def client():
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)

def test_register_user(client):
    # Cria usuário
    response = client.post(
        "/register",
        json={"username": "testuser", "password": "securepassword"}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["message"] == "User created successfully"
    assert body["username"] == "testuser"

def test_login_success(client):
    # Loga com o usuário criado
    response = client.post(
        "/login",
        json={"username": "testuser", "password": "securepassword"}
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"

def test_login_invalid_credentials(client):
    # Senha errada
    response = client.post(
        "/login",
        json={"username": "testuser", "password": "wrongpassword"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid credentials"

def test_login_non_existent_user(client):
    # Usuário inexistente
    response = client.post(
        "/login",
        json={"username": "ghost", "password": "123"}
    )
    assert response.status_code == 401

def test_register_rejects_short_username(client):
    # Handle com menos de 3 caracteres deve ser rejeitado (422 de validação).
    response = client.post(
        "/register",
        json={"username": "ab", "password": "securepassword"}
    )
    assert response.status_code == 422


def test_register_rejects_short_password(client):
    # Senha com menos de 6 caracteres deve ser rejeitada.
    response = client.post(
        "/register",
        json={"username": "validuser", "password": "123"}
    )
    assert response.status_code == 422


def test_register_rejects_invalid_chars(client):
    # Caracteres inválidos no handle devem ser rejeitados.
    response = client.post(
        "/register",
        json={"username": "bad user!", "password": "securepassword"}
    )
    assert response.status_code == 422


def test_list_users_requires_token(client):
    # Sem token deve falhar (Query obrigatório -> 422).
    response = client.get("/users")
    assert response.status_code == 422


def test_list_users_returns_registered(client):
    # Com um token válido, deve listar usuários cadastrados.
    login = client.post("/login", json={"username": "testuser", "password": "securepassword"})
    token = login.json()["access_token"]
    response = client.get("/users", params={"token": token})
    assert response.status_code == 200
    usernames = [u["username"] for u in response.json()]
    assert "testuser" in usernames
