document.querySelectorAll("[data-report-form]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm("Report this user?")) event.preventDefault();
  });
});

const incomingCalls = document.querySelector("#incoming-calls");
const incomingCallsUrl = document.body.dataset.incomingCallsUrl;

async function checkIncomingCalls() {
  const response = await fetch(incomingCallsUrl, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error("Could not check for incoming calls.");
  const calls = await response.json();
  incomingCalls.replaceChildren();
  for (const call of calls) {
    const link = document.createElement("a");
    link.href = call.url;
    link.dataset.callId = call.call_id;
    link.textContent = `Incoming ${call.mode} call from ${call.caller} · Answer`;
    incomingCalls.append(link);
  }
  incomingCalls.hidden = calls.length === 0;
}

checkIncomingCalls().catch((error) => {
  incomingCalls.hidden = false;
  incomingCalls.textContent = error.message;
});
window.setInterval(() => {
  checkIncomingCalls().catch((error) => {
    incomingCalls.hidden = false;
    incomingCalls.textContent = error.message;
  });
}, 3000);
