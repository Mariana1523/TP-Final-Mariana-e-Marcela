# Sistema de Chat Distribuído

Aplicação de chat em tempo real com arquitetura de microsserviços. Os usuários
criam uma conta e fazem login através de um serviço de autenticação e, em seguida,
trocam mensagens diretas (1-para-1) **e em grupo** via WebSockets, com o histórico
salvo no banco de dados.

## Funcionalidades

- Registro e login com JWT
- Mensagens diretas em tempo real (WebSocket) com histórico persistente
- **Chats em grupo**: criar grupo, adicionar/remover membros, sair do grupo e
  histórico por grupo
- Indicador de presença (online/offline) dos contatos

## Serviços

- **auth-service** (porta 8000) — registro, login e JWT
- **chat-service** (porta 8001) — mensagens diretas e de grupo + histórico
- **frontend** (porta 8080) — interface web
- **mongo-db** (porta 27017) — armazenamento das mensagens e grupos

## Pré-requisitos

- Docker e Docker Compose
- Python 3.9+ (apenas para os testes de frontend)

## Executar a aplicação

```bash
docker-compose up --build
```

Depois acesse http://localhost:8080

Para parar: `docker-compose down`

## Criar conta e entrar

Na tela inicial há duas abas: **LOGIN** e **CREATE ACCOUNT**.

- **CREATE ACCOUNT**: informe um handle (3–32 caracteres, apenas letras, números,
  `.`, `_` e `-`), uma senha (mínimo 6 caracteres) e confirme a senha. A conta é
  criada e você entra automaticamente.
- **LOGIN**: entra com uma conta já existente.

> Diferente da versão anterior, o botão de entrar **não cria mais contas
> silenciosamente** a partir de um handle digitado errado — o cadastro agora é
> explícito e validado tanto no cliente quanto no servidor.

## Usar grupos

1. No painel de contatos, clique em **+ GROUP**. Abre um modal onde você informa o
   nome do grupo e **seleciona os membros a partir da lista de todos os usuários
   cadastrados no banco** (com opção "select all"). Não é mais preciso digitar os
   handles manualmente.
2. Com um grupo aberto, use **+ MEMBER** para adicionar usuários (apenas o dono) e
   **LEAVE** para sair. Se o dono sair, o grupo é removido.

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
