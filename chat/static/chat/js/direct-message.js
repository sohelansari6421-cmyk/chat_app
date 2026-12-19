const messagesUrl = document.body.dataset.messagesUrl;
const messagesList = document.querySelector(".direct-messages");
const composer = document.querySelector(".direct-composer");
const messageInput = document.querySelector("#direct-message-input");
const errorMessage = document.querySelector(".direct-error");
const csrfToken = composer.querySelector("[name=csrfmiddlewaretoken]").value;
const sendButton = composer.querySelector('button[type="submit"]');
let sendActive = false;

function showError(message) {
  errorMessage.textContent = message;
  errorMessage.hidden = !message;
}

function appendMessage(message) {
  if (messagesList.querySelector(`[data-message-id="${message.id}"]`)) return;
  messagesList.querySelector(".direct-empty")?.remove();

  const article = document.createElement("article");
  article.className = `direct-message${message.is_mine ? " mine" : ""}`;
  article.dataset.messageId = message.id;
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
  article.append(time);
  messagesList.append(article);
  messagesList.scrollTop = messagesList.scrollHeight;
}

async function loadMessages() {
  const response = await fetch(messagesUrl, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error("Could not load messages. Refresh and try again.");
  const messages = await response.json();
  messages.forEach(appendMessage);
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
      body.append("text", text);
      body.append("attachment", file);
    } else {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify({ text });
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
window.setInterval(() => {
  loadMessages().catch((error) => showError(error.message));
}, 3000);
