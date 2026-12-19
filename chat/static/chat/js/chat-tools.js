const composerInput = document.querySelector("#room-message-input, #direct-message-input");
const chatTools = document.querySelector(".chat-tools");
const emojiPicker = document.querySelector(".chat-emoji-picker");
const toolStatus = document.querySelector(".chat-tool-status");
const attachmentInput = document.querySelector(".chat-attachment-input");

function showToolStatus(message) {
  toolStatus.textContent = message;
  toolStatus.hidden = !message;
}

function insertAtCursor(value) {
  const start = composerInput.selectionStart;
  const end = composerInput.selectionEnd;
  const prefix = start > 0 && !/\s$/.test(composerInput.value.slice(0, start)) ? " " : "";
  const suffix = end < composerInput.value.length && !/^\s/.test(composerInput.value.slice(end))
    ? " "
    : "";
  composerInput.setRangeText(`${prefix}${value}${suffix}`, start, end, "end");
  composerInput.focus();
}

function appendLinkedText(element, value) {
  const linkPattern = /https:\/\/[^\s]+/g;
  let cursor = 0;
  for (const match of value.matchAll(linkPattern)) {
    const rawUrl = match[0];
    const trailing = rawUrl.match(/[.,!?;:)\]]+$/)?.[0] || "";
    const url = rawUrl.slice(0, rawUrl.length - trailing.length);
    if (match.index > cursor) {
      element.append(document.createTextNode(value.slice(cursor, match.index)));
    }
    try {
      const parsedUrl = new URL(url);
      if (parsedUrl.protocol !== "https:") throw new Error("Unsupported link protocol.");
      const link = document.createElement("a");
      link.href = parsedUrl.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = url;
      element.append(link, document.createTextNode(trailing));
    } catch {
      element.append(document.createTextNode(rawUrl));
    }
    cursor = match.index + rawUrl.length;
  }
  if (cursor < value.length) {
    element.append(document.createTextNode(value.slice(cursor)));
  }
}

window.chatTools = { appendLinkedText };

const webPanel = document.querySelector("#room-web-panel");

function normalizeWebUrl(value) {
  const trimmed = value.trim();
  if (!trimmed) return null;
  try {
    const url = new URL(/^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`);
    return url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

function youtubeEmbedUrl(url) {
  let videoId = "";
  if (url.hostname === "youtu.be") {
    videoId = url.pathname.split("/").filter(Boolean)[0] || "";
  } else if (url.hostname.endsWith("youtube.com")) {
    videoId = url.searchParams.get("v") || "";
    const embedMatch = url.pathname.match(/^\/(?:embed|shorts)\/([^/?]+)/);
    if (!videoId && embedMatch) videoId = embedMatch[1];
  }
  if (!videoId) return url;
  const embed = new URL(`https://www.youtube-nocookie.com/embed/${encodeURIComponent(videoId)}`);
  for (const key of ["start", "t"]) {
    if (url.searchParams.has(key)) embed.searchParams.set("start", url.searchParams.get(key).replace(/\D/g, "") || "0");
  }
  embed.searchParams.set("autoplay", "0");
  return embed;
}

function openWebUrl(value, title = "Website") {
  if (!webPanel) return;
  const url = normalizeWebUrl(value);
  if (!url) {
    showToolStatus("Enter a valid HTTPS website address.");
    return;
  }
  const embedUrl = youtubeEmbedUrl(url);
  const isYouTube = (
    url.hostname === "youtu.be"
    || url.hostname === "youtube.com"
    || url.hostname.endsWith(".youtube.com")
  );
  if (isYouTube && embedUrl === url) {
    const frame = webPanel.querySelector(".room-web-frame");
    const empty = webPanel.querySelector(".room-web-empty");
    const newTab = webPanel.querySelector(".room-web-new-tab");
    frame.hidden = true;
    frame.src = "";
    empty.textContent = "Paste a YouTube watch or share URL to play a video here.";
    empty.hidden = false;
    newTab.href = url.toString();
    newTab.textContent = "Open YouTube in new tab";
    newTab.hidden = false;
    showToolStatus("YouTube only allows individual video links to be embedded.");
    return;
  }
  const frame = webPanel.querySelector(".room-web-frame");
  const empty = webPanel.querySelector(".room-web-empty");
  const address = webPanel.querySelector("#room-web-address-input");
  const newTab = webPanel.querySelector(".room-web-new-tab");
  webPanel.hidden = false;
  webPanel.querySelector("[data-web-panel-title]").textContent = title;
  address.value = url.toString();
  frame.src = embedUrl.toString();
  frame.hidden = false;
  empty.hidden = true;
  newTab.href = url.toString();
  newTab.hidden = false;
  showToolStatus(`${title} is open in the room.`);
}

if (webPanel) {
  const webAddressForm = webPanel.querySelector(".room-web-address");
  webAddressForm.addEventListener("submit", (event) => {
    event.preventDefault();
    openWebUrl(webAddressForm.querySelector("input").value);
  });
  webAddressForm.querySelector("[data-share-web-url]").addEventListener("click", () => {
    const url = normalizeWebUrl(webAddressForm.querySelector("input").value);
    if (!url) {
      showToolStatus("Open a valid website before sharing its link.");
      return;
    }
    insertAtCursor(url.toString());
    showToolStatus("Website link added. Send the message to share it with the room.");
  });
  webPanel.querySelector("[data-close-web-panel]").addEventListener("click", () => {
    webPanel.hidden = true;
  });
  webPanel.querySelector(".room-game-launcher").addEventListener("click", (event) => {
    const button = event.target.closest("[data-game-url]");
    if (!button) return;
    openWebUrl(button.dataset.gameUrl, button.dataset.gameName);
  });
}

chatTools.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;

  if (button.dataset.insertLink) {
    insertAtCursor(button.dataset.insertLink);
    showToolStatus("Link added to your message. Send the message to share it.");
  } else if (button.dataset.tool === "web" && webPanel) {
    webPanel.hidden = false;
    webPanel.querySelector(".room-game-launcher").hidden = true;
    webPanel.querySelector("[data-web-panel-title]").textContent = "Website";
    const address = webPanel.querySelector("#room-web-address-input");
    address.placeholder = "https://example.com";
    const empty = webPanel.querySelector(".room-web-empty");
    empty.textContent = "Enter a website or choose a game.";
    empty.hidden = false;
    webPanel.querySelector(".room-web-frame").hidden = true;
    webPanel.querySelector(".room-web-frame").src = "";
    webPanel.querySelector(".room-web-new-tab").hidden = true;
    address.focus();
  } else if (button.dataset.tool === "youtube" && webPanel) {
    webPanel.querySelector(".room-game-launcher").hidden = true;
    webPanel.hidden = false;
    webPanel.querySelector("[data-web-panel-title]").textContent = "YouTube";
    const address = webPanel.querySelector("#room-web-address-input");
    address.value = "";
    address.placeholder = "Paste a YouTube video URL";
    webPanel.querySelector(".room-web-frame").hidden = true;
    webPanel.querySelector(".room-web-frame").src = "";
    const empty = webPanel.querySelector(".room-web-empty");
    empty.textContent = "Paste a YouTube watch or share URL to play a video here.";
    empty.hidden = false;
    const newTab = webPanel.querySelector(".room-web-new-tab");
    newTab.href = "https://www.youtube.com/";
    newTab.textContent = "Open YouTube in new tab";
    newTab.hidden = false;
    address.focus();
  } else if (button.dataset.tool === "games" && webPanel) {
    webPanel.hidden = false;
    webPanel.querySelector(".room-game-launcher").hidden = false;
    webPanel.querySelector("[data-web-panel-title]").textContent = "Group games";
    webPanel.querySelector(".room-web-frame").hidden = true;
    webPanel.querySelector(".room-web-empty").hidden = false;
    webPanel.querySelector(".room-web-new-tab").hidden = true;
  } else if (button.dataset.tool === "emoji") {
    emojiPicker.hidden = !emojiPicker.hidden;
    button.setAttribute("aria-expanded", String(!emojiPicker.hidden));
    if (!emojiPicker.hidden) composerInput.focus();
  } else if (button.dataset.tool === "location") {
    if (!navigator.geolocation) {
      showToolStatus("Location sharing is not available in this browser.");
      return;
    }
    showToolStatus("Requesting location permission. Your location is shared only after you send the message.");
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const mapUrl = new URL("https://maps.google.com/");
        mapUrl.searchParams.set("q", `${coords.latitude},${coords.longitude}`);
        insertAtCursor(mapUrl.toString());
        showToolStatus("Location link added. It will be shared only when you send the message.");
      },
      (error) => {
        showToolStatus(
          error.code === error.PERMISSION_DENIED
            ? "Location permission was denied. You can enable it in your browser settings."
            : "Could not get your location. Check your browser permission and try again.",
        );
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  } else if (button.dataset.tool === "attachment") {
    attachmentInput.click();
  }
});

emojiPicker.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-emoji]");
  if (!button) return;
  insertAtCursor(button.dataset.emoji);
  emojiPicker.hidden = true;
  chatTools.querySelector('[data-tool="emoji"]').setAttribute("aria-expanded", "false");
});

attachmentInput.addEventListener("change", () => {
  const [file] = attachmentInput.files;
  if (file) {
    window.dispatchEvent(new CustomEvent("chat-attachment-selected", { detail: { file } }));
  }
  attachmentInput.value = "";
});
