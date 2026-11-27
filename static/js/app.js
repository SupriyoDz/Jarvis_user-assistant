/* ============================================================
   Jarvis Assistant — JavaScript Application
   Handles chat, voice, theme, and UI interactions
   ============================================================ */

// --- State ---
let isProcessing = false;
let isListening = false;
let chatHistory = [];

// --- DOM Elements ---
const chatArea = document.getElementById('chatArea');
const welcomeScreen = document.getElementById('welcomeScreen');
const messagesContainer = document.getElementById('messagesContainer');
const queryInput = document.getElementById('queryInput');
const sendBtn = document.getElementById('sendBtn');
const voiceBtn = document.getElementById('voiceBtn');
const statusDot = document.getElementById('statusDot');
const statusText = document.getElementById('statusText');
const llmStatus = document.getElementById('llmStatus');
const greeting = document.getElementById('greeting');

// --- Initialization ---
document.addEventListener('DOMContentLoaded', () => {
    setGreeting();
    checkStatus();
    setupInputHandlers();
});

function setGreeting() {
    const hour = new Date().getHours();
    let greet;
    if (hour < 12) greet = 'Good Morning';
    else if (hour < 18) greet = 'Good Afternoon';
    else greet = 'Good Evening';
    greeting.textContent = `${greet} ☀️`;
}

function setupInputHandlers() {
    // Auto-resize textarea
    queryInput.addEventListener('input', () => {
        queryInput.style.height = 'auto';
        queryInput.style.height = Math.min(queryInput.scrollHeight, 120) + 'px';
    });

    // Enter to send (Shift+Enter for newline)
    queryInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });
}

// --- API Calls ---
async function checkStatus() {
    try {
        const resp = await fetch('/api/status');
        const data = await resp.json();
        if (data.ok) {
            setStatus('ready');
            const llmInfo = data.llm_configured
                ? `LLM: ${data.llm_model} ✓`
                : 'LLM: Not configured (keyword mode)';
            llmStatus.textContent = llmInfo;
        }
    } catch (err) {
        setStatus('error');
        llmStatus.textContent = 'Connection error';
    }
}

async function sendMessage() {
    const query = queryInput.value.trim();
    if (!query || isProcessing) return;

    // Hide welcome screen
    welcomeScreen.style.display = 'none';

    // Add user message
    addMessage('user', query);
    queryInput.value = '';
    queryInput.style.height = 'auto';

    // Show typing indicator
    setStatus('processing');
    const typingEl = addTypingIndicator();

    try {
        isProcessing = true;
        sendBtn.disabled = true;

        const resp = await fetch('/api/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query }),
        });

        const data = await resp.json();

        // Remove typing indicator
        typingEl.remove();

        // Add bot response
        addMessage('bot', data.reply || data.error || 'No response', data);
        setStatus('ready');
    } catch (err) {
        typingEl.remove();
        addMessage('bot', 'Connection error. Please check if the server is running.', { ok: false, error: err.message });
        setStatus('error');
    } finally {
        isProcessing = false;
        sendBtn.disabled = false;
        queryInput.focus();
    }
}

function sendQuick(text) {
    queryInput.value = text;
    sendMessage();
}

async function startVoice() {
    if (isListening || isProcessing) return;

    isListening = true;
    voiceBtn.classList.add('listening');
    setStatus('listening');

    try {
        const resp = await fetch('/api/voice', { method: 'POST' });
        const data = await resp.json();

        if (data.ok && data.text) {
            queryInput.value = data.text;
            sendMessage();
        } else {
            addMessage('bot', data.error || 'Could not understand audio. Please try again.', { ok: false });
        }
    } catch (err) {
        addMessage('bot', 'Voice input failed. Check microphone access.', { ok: false, error: err.message });
    } finally {
        isListening = false;
        voiceBtn.classList.remove('listening');
        setStatus('ready');
    }
}

// --- UI Helpers ---
function setStatus(state) {
    statusDot.className = 'status-dot';
    switch (state) {
        case 'ready':
            statusText.textContent = 'Ready';
            break;
        case 'listening':
            statusDot.classList.add('listening');
            statusText.textContent = 'Listening...';
            break;
        case 'processing':
            statusDot.classList.add('processing');
            statusText.textContent = 'Processing...';
            break;
        case 'error':
            statusDot.classList.add('error');
            statusText.textContent = 'Error';
            break;
    }
}

function addMessage(role, text, data = null) {
    const time = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const avatar = role === 'user' ? '👤' : '⚡';

    const messageEl = document.createElement('div');
    messageEl.className = `message ${role}`;

    let badges = '';
    if (data) {
        if (data.used_llm) badges += '<span class="message-badge badge-llm">AI</span>';
        if (data.action && data.action !== 'chat') badges += `<span class="message-badge badge-action">${data.action}</span>`;
        if (data.error) badges += '<span class="message-badge badge-error">Error</span>';
    }

    let dataCard = '';
    if (data && data.data && Object.keys(data.data).length > 0) {
        dataCard = `
            <div class="data-card">
                <div class="data-card-title">Retrieved Data</div>
                <div class="data-card-content">${formatData(data.data)}</div>
            </div>
        `;
    }
    if (data && data.extracted_values && Object.keys(data.extracted_values).length > 0) {
        dataCard += `
            <div class="data-card">
                <div class="data-card-title">Extracted Values</div>
                <div class="data-card-content">${formatData(data.extracted_values)}</div>
            </div>
        `;
    }

    messageEl.innerHTML = `
        <div class="message-avatar">${avatar}</div>
        <div class="message-content">
            <div class="message-bubble">${escapeHtml(text)}</div>
            ${dataCard}
            <div class="message-meta">
                <span class="message-time">${time}</span>
                ${badges}
            </div>
        </div>
    `;

    messagesContainer.appendChild(messageEl);
    scrollToBottom();

    chatHistory.push({ role, text, time, data });
}

function addTypingIndicator() {
    const el = document.createElement('div');
    el.className = 'message bot';
    el.innerHTML = `
        <div class="message-avatar">⚡</div>
        <div class="message-content">
            <div class="message-bubble">
                <div class="typing-indicator">
                    <span></span><span></span><span></span>
                </div>
            </div>
        </div>
    `;
    messagesContainer.appendChild(el);
    scrollToBottom();
    return el;
}

function scrollToBottom() {
    chatArea.scrollTop = chatArea.scrollHeight;
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function formatData(obj) {
    if (typeof obj === 'string') return escapeHtml(obj);
    return Object.entries(obj)
        .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
        .join('\n');
}

function clearChat() {
    messagesContainer.innerHTML = '';
    welcomeScreen.style.display = 'flex';
    chatHistory = [];
}

// --- Theme ---
function toggleTheme() {
    const html = document.documentElement;
    const current = html.getAttribute('data-theme');
    const next = current === 'dark' ? 'light' : 'dark';
    html.setAttribute('data-theme', next);
    document.getElementById('themeIcon').textContent = next === 'dark' ? '🌙' : '☀️';
    localStorage.setItem('jarvis-theme', next);
}

// Load saved theme
(function() {
    const saved = localStorage.getItem('jarvis-theme');
    if (saved) {
        document.documentElement.setAttribute('data-theme', saved);
        const icon = document.getElementById('themeIcon');
        if (icon) icon.textContent = saved === 'dark' ? '🌙' : '☀️';
    }
})();

// --- Sidebar ---
function toggleSidebar() {
    const sidebar = document.getElementById('sidebar');
    if (window.innerWidth <= 768) {
        sidebar.classList.toggle('open');
        // Toggle overlay
        let overlay = document.querySelector('.sidebar-overlay');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.className = 'sidebar-overlay';
            overlay.onclick = () => {
                sidebar.classList.remove('open');
                overlay.classList.remove('active');
            };
            document.body.appendChild(overlay);
        }
        overlay.classList.toggle('active');
    } else {
        sidebar.classList.toggle('collapsed');
    }
}
