const roomChannel = document.body.dataset.channel;
const messagesUrl = document.body.dataset.messagesUrl;
const messagesList = document.querySelector(".room-chat-messages");
const composer = document.querySelector(".room-chat-composer");
const messageInput = document.querySelector("#room-message-input");
const errorMessage = document.querySelector(".room-chat-error");
const csrfToken = composer.querySelector("[name=csrfmiddlewaretoken]").value;
const sendButton = composer.querySelector('button[type="submit"]');
let chatSessionId = crypto.randomUUID();
let sendActive = false;
let leaving = false;

function showError(message) {
  errorMessage.textContent = message;
  errorMessage.hidden = !message;
}

function appendMessage(message) {
  if (messagesList.querySelector(`[data-message-id="${message.id}"]`)) return;
  messagesList.querySelector(".room-chat-empty")?.remove();

  const article = document.createElement("article");
  article.className = "room-message";
  article.dataset.messageId = message.id;
  const author = document.createElement("strong");
  author.textContent = message.author;
  if (message.text) {
    const text = document.createElement("p");
    window.chatTools.appendLinkedText(text, message.text);
    article.append(text);
  }
  if (message.attachment_url) {
    const attachment = document.createElement("a");
    attachment.className = "chat-attachment-link";
    attachment.href = message.attachment_url;
    attachment.textContent = `📎 ${message.attachment_name || "Download attachment"}`;
    article.append(attachment);
  }
  const time = document.createElement("time");
  time.dateTime = message.created_at;
  time.textContent = new Intl.DateTimeFormat([], {
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(message.created_at));
  article.append(author, time);
  messagesList.append(article);
  messagesList.scrollTop = messagesList.scrollHeight;
}

async function loadMessages() {
  if (leaving) return;
  const response = await fetch(
    `${messagesUrl}?channel=${encodeURIComponent(roomChannel)}&session_id=${encodeURIComponent(chatSessionId)}`,
    {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
    },
  );
  const result = await response.json();
  if (response.status === 409 && result.error === "Chat session expired.") {
    chatSessionId = crypto.randomUUID();
    messagesList.replaceChildren();
    const empty = document.createElement("p");
    empty.className = "room-chat-empty";
    empty.textContent = "Your room session expired. Start a new conversation.";
    messagesList.append(empty);
    await loadMessages();
    return;
  }
  if (!response.ok) throw new Error(result.error || "Could not load room messages.");
  result.forEach(appendMessage);
}

async function sendMessage(text, file = null) {
  if (sendActive || (!text && !file)) return;
  sendActive = true;
  sendButton.disabled = true;
  showError("");
  try {
    let body;
    const headers = { "X-CSRFToken": csrfToken };
    if (file) {
      body = new FormData();
      body.append("channel", roomChannel);
      body.append("session_id", chatSessionId);
      body.append("text", text);
      body.append("attachment", file);
    } else {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify({
        action: "send",
        channel: roomChannel,
        session_id: chatSessionId,
        text,
      });
    }
    const response = await fetch(messagesUrl, {
      method: "POST",
      credentials: "same-origin",
      headers,
      body,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not send message.");
    appendMessage(result);
    messageInput.value = "";
  } catch (error) {
    showError(error.message);
  } finally {
    sendActive = false;
    sendButton.disabled = false;
    messageInput.focus();
  }
}

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  await sendMessage(messageInput.value.trim());
});

window.addEventListener("chat-attachment-selected", (event) => {
  sendMessage(messageInput.value.trim(), event.detail.file);
});

loadMessages().catch((error) => showError(error.message));
const messagePollTimer = window.setInterval(() => {
  loadMessages().catch((error) => showError(error.message));
}, 3000);

window.addEventListener("pagehide", () => {
  leaving = true;
  window.clearInterval(messagePollTimer);
  fetch(messagesUrl, {
    method: "POST",
    credentials: "same-origin",
    keepalive: true,
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken,
    },
    body: JSON.stringify({
      action: "leave",
      channel: roomChannel,
      session_id: chatSessionId,
      text: "",
    }),
  });
});
