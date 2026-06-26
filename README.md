# Sistema de Chat Distribuído

Aplicação de chat em tempo real com arquitetura de microsserviços. Os usuários se
registram e fazem login através de um serviço de autenticação e, em seguida, trocam
mensagens diretas via WebSockets, com o histórico salvo no banco de dados.

## Serviços

- **auth-service** (porta 8000) — registro, login e JWT
- **chat-service** (porta 8001) — mensagens em tempo real e histórico
- **frontend** (porta 8080) — interface web
- **mongo-db** (porta 27017) — armazenamento das mensagens

## Pré-requisitos

- Docker e Docker Compose
- Python 3.9+ (apenas para os testes de frontend)

## Executar a aplicação

```bash
docker-compose up --build
```

Depois acesse http://localhost:8080

Para parar: `docker-compose down`

## Executar os testes de backend

```bash
docker-compose up -d
docker-compose exec tester pip install -r requirements-dev.txt
docker-compose exec tester pytest auth/tests chat/tests tests/integration/test_backend.py tests/concurrency
```

## Executar os testes de frontend

Estes testes rodam localmente (fora do Docker) com o Playwright. Mantenha a aplicação
em execução antes de rodá-los.

```bash
pip install pytest pytest-playwright
playwright install
pytest tests/integration/test_frontend.py
```

No Windows, se `pytest` ou `playwright` não forem reconhecidos, use `python -m`:

```bash
python -m pip install pytest pytest-playwright
python -m playwright install
python -m pytest tests/integration/test_frontend.py
```

## Autoras

- Mariana
- Marcela
