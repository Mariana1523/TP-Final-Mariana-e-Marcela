import pytest
from playwright.sync_api import Page, expect

FRONTEND_URL = "http://localhost:8080"


def test_frontend_login_flow(page: Page):
    """
    Testa se a página carrega, se o login libera a tela de chat
    e se os elementos visuais aparecem.
    """
    page.goto(FRONTEND_URL)

    # Título real da aba
    expect(page).to_have_title("NODE://distributed-chat")

    page.fill("#username", "mariana_front")
    page.fill("#password", "123456")

    # Botão de login real: "> CONNECT"
    page.click("button:has-text('CONNECT')")

    # A tela de chat deve ficar visível (perde o display:none)
    chat_box = page.locator("#chat-box")
    expect(chat_box).to_be_visible(timeout=5000)

    # O handle do usuário deve aparecer no topo (NODE://<current-user>)
    current_user_span = page.locator("#current-user")
    expect(current_user_span).to_have_text("mariana_front")


def test_frontend_send_message(page: Page):
    # Setup: logar primeiro
    page.goto(FRONTEND_URL)
    page.fill("#username", "mariana_sender")
    page.fill("#password", "123")
    page.click("button:has-text('CONNECT')")
    page.locator("#chat-box").wait_for(state="visible")

    # 1. Definir destinatária (dispara loadHistory no onchange)
    page.fill("#recipient", "marcela_receiver")

    # 2. Escrever a mensagem
    test_msg = "Mensagem enviada pelo Playwright"
    page.fill("#message", test_msg)

    # 3. Enviar (botão "SEND ▸")
    page.click("button:has-text('SEND')")

    # 4. Confirmar que a mensagem apareceu no log
    chat_log = page.locator("#chat-log")
    expect(chat_log).to_contain_text(test_msg)