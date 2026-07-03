const AUTH = 'http://localhost:8000';
const CHAT = 'http://localhost:8001';

let token = "";
let ws = null;
let myUser = "";

let onlineUsers = new Set();
let groups = [];
let lastContacts = [];
let currentTarget = null; // { type:'user'|'group', name }
let allUsers = [];           // todos os handles cadastrados (para o autocomplete)
let recipientHighlight = -1; // índice destacado no dropdown (navegação por teclado)

/* ============ AUTH ============ */
let authMode = 'login'; // 'login' | 'register'

function setAuthMode(mode) {
    authMode = mode;
    const isReg = mode === 'register';
    document.getElementById('tab-login').classList.toggle('active', !isReg);
    document.getElementById('tab-register').classList.toggle('active', isReg);
    document.getElementById('confirm-field').style.display = isReg ? '' : 'none';
    document.getElementById('auth-submit').innerHTML = isReg ? '+ CREATE ACCOUNT' : '&gt; CONNECT';
    document.getElementById('auth-hint').style.display = isReg ? '' : 'none';
    document.getElementById('password').setAttribute(
        'autocomplete', isReg ? 'new-password' : 'current-password'
    );
    setStatus('');
}

function setStatus(text, ok) {
    const el = document.getElementById('auth-status');
    el.innerText = text || '';
    el.style.color = ok ? 'var(--lime)' : 'var(--magenta)';
}

function handleAuthEnter(e) { if (e.key === 'Enter') submitAuth(); }

// Validação no cliente — espelha as regras do servidor para dar feedback imediato.
function validateCredentials(u, p, confirm) {
    if (!u || !p) return "Informe usuário e senha.";
    if (authMode === 'register') {
        if (u.length < 3 || u.length > 32) return "Handle deve ter de 3 a 32 caracteres.";
        if (!/^[A-Za-z0-9_.-]+$/.test(u)) return "Handle só pode conter letras, números, '.', '_' e '-'.";
        if (p.length < 6) return "A senha deve ter no mínimo 6 caracteres.";
        if (p !== confirm) return "As senhas não conferem.";
    }
    return null;
}

async function submitAuth() {
    const u = document.getElementById('username').value.trim();
    const p = document.getElementById('password').value;
    const confirm = document.getElementById('password-confirm').value;

    const validationError = validateCredentials(u, p, confirm);
    if (validationError) { setStatus(validationError); return; }

    try {
        if (authMode === 'register') {
            setStatus("Criando conta...");
            const reg = await fetch(`${AUTH}/register`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username: u, password: p })
            });
            if (reg.status === 400) { setStatus("Esse handle já está em uso."); return; }
            if (reg.status === 422) {
                const err = await reg.json().catch(() => ({}));
                setStatus(extractDetail(err) || "Dados inválidos.");
                return;
            }
            if (reg.status !== 201) { setStatus("Falha no registro. Tente novamente."); return; }
            setStatus("Conta criada! Entrando...", true);
        } else {
            setStatus("Conectando...");
        }

        // Login (tanto para o fluxo de login quanto logo após o registro).
        const res = await fetch(`${AUTH}/login`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: u, password: p })
        });

        if (res.status === 401) {
            setStatus(authMode === 'register'
                ? "Conta criada, mas o login falhou. Tente entrar."
                : "Usuário ou senha inválidos. Não tem conta? Use CREATE ACCOUNT.");
            return;
        }
        if (!res.ok) { setStatus("Falha ao conectar. Tente novamente."); return; }

        const data = await res.json();
        if (!data.access_token) { setStatus("Falha ao obter token."); return; }

        token = data.access_token;
        myUser = u;
        document.getElementById('auth-box').style.display = 'none';
        document.getElementById('chat-box').style.display = 'flex';
        document.getElementById('current-user').innerText = u;
        updateGroupButtons();
        connectWS();
        loadContacts();
        loadGroups();
        loadAllUsers();
        startGroupPolling();
    } catch (e) {
        console.error(e);
        setStatus("Erro de conexão: " + e.message);
    }
}

// Extrai mensagem de erro de validação do FastAPI (422).
function extractDetail(err) {
    if (!err || !err.detail) return null;
    if (typeof err.detail === 'string') return err.detail;
    if (Array.isArray(err.detail) && err.detail[0]) return err.detail[0].msg;
    return null;
}

/* ============ DADOS ============ */
function contactName(c) {
    // Robustez: aceita tanto objeto {username,...} quanto string.
    if (c && typeof c === 'object') return c.username;
    return c;
}

async function loadContacts() {
    try {
        const res = await fetch(`${CHAT}/contacts?token=${token}`);
        const contacts = await res.json();
        contacts.forEach(c => { if (c && c.online) onlineUsers.add(contactName(c)); });
        lastContacts = contacts;
        renderRail();
    } catch (e) { console.error("Error loading contacts", e); }
}

async function loadGroups() {
    try {
        const res = await fetch(`${CHAT}/groups?token=${token}`);
        groups = await res.json();
        renderRail();
    } catch (e) { console.error("Error loading groups", e); }
}

// Fallback: recarrega grupos periodicamente, caso uma notificação por WS
// seja perdida (ex.: usuário estava offline quando foi adicionado).
let groupPollTimer = null;
function startGroupPolling() {
    if (groupPollTimer) clearInterval(groupPollTimer);
    groupPollTimer = setInterval(() => { loadGroups(); loadAllUsers(); }, 15000);
}

/* ============ AUTOCOMPLETE DO TARGET ============ */
async function loadAllUsers() {
    try {
        const res = await fetch(`${AUTH}/users?token=${token}`);
        if (!res.ok) return;
        const users = await res.json();
        // Não faz sentido conversar consigo mesmo.
        allUsers = users.map(u => u.username).filter(name => name && name !== myUser);
    } catch (e) { console.error("Error loading users", e); }
}

function openRecipientDropdown() {
    // Garante lista atualizada e mostra opções filtradas pelo valor atual.
    if (allUsers.length === 0) loadAllUsers();
    renderRecipientDropdown(document.getElementById('recipient').value);
}

function onRecipientInput() {
    recipientHighlight = -1;
    renderRecipientDropdown(document.getElementById('recipient').value);
}

function renderRecipientDropdown(filter) {
    const box = document.getElementById('recipient-dropdown');
    const q = (filter || '').trim().toLowerCase();

    // Filtra por substring; quem começa com o texto digitado vem primeiro.
    let matches = allUsers.filter(name => name.toLowerCase().includes(q));
    matches.sort((a, b) => {
        const aStarts = a.toLowerCase().startsWith(q) ? 0 : 1;
        const bStarts = b.toLowerCase().startsWith(q) ? 0 : 1;
        if (aStarts !== bStarts) return aStarts - bStarts;
        return a.localeCompare(b);
    });

    if (matches.length === 0) {
        box.innerHTML = '<div class="rec-empty">nenhum usuário encontrado</div>';
        box.style.display = 'block';
        return;
    }

    box.innerHTML = '';
    matches.forEach((name, i) => {
        const item = document.createElement('div');
        item.className = 'rec-item' + (i === recipientHighlight ? ' highlight' : '');
        const dot = onlineUsers.has(name) ? '<span class="rec-dot online"></span>' : '<span class="rec-dot"></span>';
        item.innerHTML = dot + `<span>${name}</span>`;
        // mousedown em vez de click: dispara antes do blur do input fechar o dropdown.
        item.onmousedown = (e) => { e.preventDefault(); pickRecipient(name); };
        box.appendChild(item);
    });
    box.style.display = 'block';
}

function pickRecipient(name) {
    document.getElementById('recipient').value = name;
    closeRecipientDropdown();
    selectContact(name, null);
}

function closeRecipientDropdown() {
    const box = document.getElementById('recipient-dropdown');
    if (box) box.style.display = 'none';
    recipientHighlight = -1;
}

function onRecipientKeydown(e) {
    const box = document.getElementById('recipient-dropdown');
    const items = box ? box.querySelectorAll('.rec-item') : [];

    if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (items.length === 0) return;
        recipientHighlight = Math.min(recipientHighlight + 1, items.length - 1);
        updateHighlight(items);
    } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (items.length === 0) return;
        recipientHighlight = Math.max(recipientHighlight - 1, 0);
        updateHighlight(items);
    } else if (e.key === 'Enter') {
        if (recipientHighlight >= 0 && items[recipientHighlight]) {
            e.preventDefault();
            pickRecipient(items[recipientHighlight].innerText.trim());
        } else {
            closeRecipientDropdown();
            loadHistory();
        }
    } else if (e.key === 'Escape') {
        closeRecipientDropdown();
    }
}

function updateHighlight(items) {
    items.forEach((el, i) => el.classList.toggle('highlight', i === recipientHighlight));
    if (items[recipientHighlight]) items[recipientHighlight].scrollIntoView({ block: 'nearest' });
}

// Fecha o dropdown ao clicar fora do campo.
document.addEventListener('click', (e) => {
    const wrap = document.querySelector('.recipient-wrap');
    if (wrap && !wrap.contains(e.target)) closeRecipientDropdown();
});

/* ============ RENDER ============ */
function renderRail() {
    const list = document.getElementById('contact-list');
    list.innerHTML = "";

    const newBtn = document.createElement('div');
    newBtn.className = 'contact-item new-group';
    newBtn.innerText = '+ GROUP';
    newBtn.onclick = createGroupPrompt;
    list.appendChild(newBtn);

    groups.forEach(g => {
        const div = document.createElement('div');
        const active = currentTarget && currentTarget.type === 'group' && currentTarget.name === g.name;
        div.className = 'contact-item is-group' + (active ? ' active' : '');
        div.innerText = '# ' + g.name;
        div.onclick = () => selectGroup(g.name, div);
        list.appendChild(div);
    });

    lastContacts.forEach(c => {
        const name = contactName(c);
        if (!name) return;
        const div = document.createElement('div');
        const online = onlineUsers.has(name);
        const active = currentTarget && currentTarget.type === 'user' && currentTarget.name === name;
        div.className = 'contact-item' + (online ? ' online' : '') + (active ? ' active' : '');
        div.innerText = name;
        div.onclick = () => selectContact(name, div);
        list.appendChild(div);
    });
}

function setActive(element) {
    document.querySelectorAll('.contact-item').forEach(el => el.classList.remove('active'));
    if (element) element.classList.add('active');
}

function updateGroupButtons() {
    const inGroup = !!(currentTarget && currentTarget.type === 'group');
    const addBtn = document.getElementById('btn-add-member');
    const leaveBtn = document.getElementById('btn-leave');
    if (addBtn) addBtn.style.display = inGroup ? '' : 'none';
    if (leaveBtn) leaveBtn.style.display = inGroup ? '' : 'none';
}

function updateChannelMeta() {
    const meta = document.querySelector('.conn-meta');
    if (!meta) return;
    if (currentTarget && currentTarget.type === 'group') {
        const g = groups.find(x => x.name === currentTarget.name);
        meta.innerText = `[ group · ${g ? g.members.length : 0} members ]`;
    } else {
        meta.innerText = '[ encrypted channel ]';
    }
}

/* ============ SELEÇÃO ============ */
function selectContact(name, element) {
    currentTarget = { type: 'user', name };
    document.getElementById('recipient').value = name;
    setActive(element);
    updateGroupButtons();
    updateChannelMeta();
    loadHistory();
}

function selectGroup(name, element) {
    currentTarget = { type: 'group', name };
    document.getElementById('recipient').value = '#' + name;
    setActive(element);
    updateGroupButtons();
    updateChannelMeta();
    loadGroupHistory(name);
}

async function loadHistory() {
    const raw = document.getElementById('recipient').value;
    const log = document.getElementById('chat-log');
    if (!raw) return;

    if (raw.startsWith('#')) {
        const gname = raw.slice(1).trim();
        currentTarget = { type: 'group', name: gname };
        updateGroupButtons();
        return loadGroupHistory(gname);
    }

    currentTarget = { type: 'user', name: raw };
    updateGroupButtons();
    updateChannelMeta();
    log.innerHTML = '<div style="text-align:center; color:#888;">Loading...</div>';
    try {
        const res = await fetch(`${CHAT}/history/${raw}?token=${token}`);
        const messages = await res.json();
        log.innerHTML = '';
        messages.forEach(m => appendMessage(m.sender, m.content, m.sender === myUser, m.timestamp));
    } catch (e) { log.innerHTML = 'Error loading history.'; }
}

async function loadGroupHistory(groupName) {
    const log = document.getElementById('chat-log');
    updateChannelMeta();
    log.innerHTML = '<div style="text-align:center; color:#888;">Loading...</div>';
    try {
        const res = await fetch(`${CHAT}/group_history/${groupName}?token=${token}`);
        if (!res.ok) { log.innerHTML = 'Cannot open this group.'; return; }
        const messages = await res.json();
        log.innerHTML = '';
        messages.forEach(m => appendMessage(m.sender, m.content, m.sender === myUser, m.timestamp));
    } catch (e) { log.innerHTML = 'Error loading group history.'; }
}

/* ============ WS ============ */
function connectWS() {
    ws = new WebSocket(`${CHAT.replace('http', 'ws')}/ws?token=${token}`);
    ws.onmessage = function (event) {
        const data = JSON.parse(event.data);

        if (data.type === 'presence') {
            if (data.online) onlineUsers.add(data.user); else onlineUsers.delete(data.user);
            renderRail();
            return;
        }
        if (data.type === 'presence_snapshot') {
            (data.online || []).forEach(u => onlineUsers.add(u));
            renderRail();
            return;
        }
        if (data.type === 'group_update') {
            // Fomos adicionados/criados em um grupo (ou removidos): recarrega a lista.
            loadGroups();
            return;
        }

        const isMe = data.from === "Me";
        const senderName = isMe ? myUser : data.from;

        if (data.group) {
            if (currentTarget && currentTarget.type === 'group' && currentTarget.name === data.group) {
                appendMessage(senderName, data.msg, isMe, new Date().toISOString());
            }
            return;
        }

        const openUser = currentTarget && currentTarget.type === 'user' ? currentTarget.name : null;
        if (isMe || senderName === openUser) {
            appendMessage(senderName, data.msg, isMe, new Date().toISOString());
        }
        if (!isMe) loadContacts();
    };
}

function sendMessage() {
    const input = document.getElementById('message');
    const msg = input.value;
    if (!ws || !msg) return;

    if (currentTarget && currentTarget.type === 'group') {
        ws.send(JSON.stringify({ group: currentTarget.name, msg }));
        input.value = '';
        return;
    }
    const recipient = document.getElementById('recipient').value;
    if (recipient) {
        ws.send(JSON.stringify({ to: recipient, msg }));
        input.value = '';
        loadContacts();
    }
}

function handleEnter(e) { if (e.key === 'Enter') sendMessage(); }

function appendMessage(sender, text, isMe, timestamp) {
    const log = document.getElementById('chat-log');
    const div = document.createElement('div');
    const time = new Date(timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    div.className = 'msg ' + (isMe ? 'sent' : 'received');
    div.innerHTML = `${!isMe ? `<b>${sender}</b><br>` : ''}${text}<span class="msg-meta">${time}</span>`;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
}

/* ============ GRUPOS (UI) ============ */
async function createGroupPrompt() {
    // Abre o modal e carrega a lista de usuários do banco.
    document.getElementById('group-name').value = '';
    document.getElementById('group-modal-status').innerText = '';
    document.getElementById('select-all-users').checked = false;
    const picker = document.getElementById('user-picker');
    picker.innerHTML = '<div class="picker-empty">loading users…</div>';
    document.getElementById('group-modal').style.display = 'flex';

    try {
        const res = await fetch(`${AUTH}/users?token=${token}`);
        if (!res.ok) {
            picker.innerHTML = '<div class="picker-empty">não foi possível carregar usuários.</div>';
            return;
        }
        const users = await res.json();
        // Não faz sentido se adicionar como "membro" — o dono já entra no grupo.
        const others = users.map(u => u.username).filter(name => name && name !== myUser);

        if (others.length === 0) {
            picker.innerHTML = '<div class="picker-empty">nenhum outro usuário cadastrado ainda.</div>';
            return;
        }

        picker.innerHTML = '';
        others.forEach(name => {
            const id = 'usr_' + name;
            const row = document.createElement('label');
            row.className = 'user-row';
            row.innerHTML =
                `<input type="checkbox" class="user-check" value="${name}" id="${id}" onchange="syncSelectAll()" />` +
                `<span>${name}</span>`;
            picker.appendChild(row);
        });
    } catch (e) {
        picker.innerHTML = '<div class="picker-empty">erro: ' + e.message + '</div>';
    }
}

function closeGroupModal() {
    document.getElementById('group-modal').style.display = 'none';
}

function toggleAllUsers() {
    const checked = document.getElementById('select-all-users').checked;
    document.querySelectorAll('.user-check').forEach(c => { c.checked = checked; });
}

// Mantém o "select all" coerente quando o usuário marca/desmarca individualmente.
function syncSelectAll() {
    const all = document.querySelectorAll('.user-check');
    const checked = document.querySelectorAll('.user-check:checked');
    const master = document.getElementById('select-all-users');
    master.checked = all.length > 0 && checked.length === all.length;
}

async function confirmCreateGroup() {
    const name = document.getElementById('group-name').value.trim();
    const status = document.getElementById('group-modal-status');
    if (!name) { status.innerText = 'Informe o nome do grupo.'; return; }

    const members = Array.from(document.querySelectorAll('.user-check:checked')).map(c => c.value);

    try {
        const res = await fetch(`${CHAT}/groups?token=${token}`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, members })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            status.innerText = 'Erro: ' + (err.detail || res.status);
            return;
        }
        const created = await res.json();
        closeGroupModal();
        await loadGroups();
        selectGroup(created.name, null);
    } catch (e) {
        status.innerText = 'Erro ao criar grupo: ' + e.message;
    }
}

async function addMemberPrompt() {
    if (!currentTarget || currentTarget.type !== 'group') { alert("Abra um grupo primeiro."); return; }

    const groupName = currentTarget.name;
    document.getElementById('addmember-group-label').innerText = '// add to #' + groupName;
    document.getElementById('addmember-status').innerText = '';
    document.getElementById('addmember-select-all').checked = false;
    const picker = document.getElementById('addmember-picker');
    picker.innerHTML = '<div class="picker-empty">loading users…</div>';
    document.getElementById('addmember-modal').style.display = 'flex';

    try {
        const res = await fetch(`${AUTH}/users?token=${token}`);
        if (!res.ok) {
            picker.innerHTML = '<div class="picker-empty">não foi possível carregar usuários.</div>';
            return;
        }
        const users = await res.json();

        // Membros que já fazem parte do grupo não devem aparecer.
        const g = groups.find(x => x.name === groupName);
        const existing = new Set(g ? g.members : []);
        const candidates = users.map(u => u.username).filter(name => name && !existing.has(name));

        if (candidates.length === 0) {
            picker.innerHTML = '<div class="picker-empty">todos os usuários já estão no grupo.</div>';
            return;
        }

        picker.innerHTML = '';
        candidates.forEach(name => {
            const row = document.createElement('label');
            row.className = 'user-row';
            row.innerHTML =
                `<input type="checkbox" class="addmember-check" value="${name}" onchange="syncAddMemberSelectAll()" />` +
                `<span>${name}</span>`;
            picker.appendChild(row);
        });
    } catch (e) {
        picker.innerHTML = '<div class="picker-empty">erro: ' + e.message + '</div>';
    }
}

function closeAddMemberModal() {
    document.getElementById('addmember-modal').style.display = 'none';
}

function toggleAllAddMembers() {
    const checked = document.getElementById('addmember-select-all').checked;
    document.querySelectorAll('.addmember-check').forEach(c => { c.checked = checked; });
}

function syncAddMemberSelectAll() {
    const all = document.querySelectorAll('.addmember-check');
    const checked = document.querySelectorAll('.addmember-check:checked');
    document.getElementById('addmember-select-all').checked =
        all.length > 0 && checked.length === all.length;
}

async function confirmAddMembers() {
    if (!currentTarget || currentTarget.type !== 'group') return;
    const groupName = currentTarget.name;
    const status = document.getElementById('addmember-status');
    const selected = Array.from(document.querySelectorAll('.addmember-check:checked')).map(c => c.value);

    if (selected.length === 0) { status.innerText = 'Selecione ao menos um usuário.'; return; }

    status.innerText = 'Adicionando...';
    try {
        // O backend adiciona um membro por vez; envia um pedido para cada selecionado.
        for (const username of selected) {
            const res = await fetch(`${CHAT}/groups/${encodeURIComponent(groupName)}/members?token=${token}`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username })
            });
            if (!res.ok) {
                const body = await res.json().catch(() => ({}));
                status.innerText = `Erro ao adicionar "${username}": ` + (body.detail || res.status);
                return;
            }
        }
        closeAddMemberModal();
        await loadGroups();
        updateChannelMeta();
    } catch (e) {
        status.innerText = 'Erro: ' + e.message;
    }
}

async function leaveCurrentGroup() {
    if (!currentTarget || currentTarget.type !== 'group') { alert("Abra um grupo primeiro."); return; }
    if (!confirm(`Sair do grupo "${currentTarget.name}"?`)) return;
    try {
        await fetch(`${CHAT}/groups/${encodeURIComponent(currentTarget.name)}/leave?token=${token}`, { method: 'POST' });
        currentTarget = null;
        document.getElementById('recipient').value = '';
        document.getElementById('chat-log').innerHTML = '';
        updateGroupButtons();
        updateChannelMeta();
        await loadGroups();
    } catch (e) { alert("Erro: " + e.message); }
}
