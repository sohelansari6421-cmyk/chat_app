const callApiUrl = document.body.dataset.apiUrl;
const friendsUrl = document.body.dataset.friendsUrl;
const csrfToken = document.body.dataset.csrfToken;
const callMode = document.body.dataset.mode;
const isCaller = document.body.dataset.isCaller === "true";
const isIncoming = document.body.dataset.isIncoming === "true";
const remoteName = document.body.dataset.personName;
const iceServers = JSON.parse(document.querySelector("#ice-servers").textContent);
const callStatus = document.querySelector("#call-status");
const callError = document.querySelector(".call-error");
const localVideo = document.querySelector(".local-video");
const remoteVideo = document.querySelector(".remote-video");
const remoteAudio = document.querySelector(".remote-audio");
const placeholder = document.querySelector(".remote-placeholder");
const actions = document.querySelector(".call-actions");

let localStream = null;
let peer = null;
let audioSender = null;
let videoSender = null;
let localReady = false;
let latestSignalId = 0;
let callState = "ringing";
let callerReady = false;
let calleeReady = false;
let offerSent = false;
let remoteDescriptionSet = false;
let pendingCandidates = [];
let pollActive = false;

function showError(message) {
  callError.textContent = message;
  callError.hidden = !message;
}

async function postCallUpdate(payload) {
  const response = await fetch(callApiUrl, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken,
    },
    body: JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Call update failed.");
  return result;
}

function stopLocalDevices() {
  if (localStream) {
    localStream.getTracks().forEach((track) => track.stop());
    localStream = null;
  }
  if (localVideo) localVideo.srcObject = null;
  if (peer) {
    peer.close();
    peer = null;
  }
}

async function ensurePeer() {
  if (peer) return peer;
  peer = new RTCPeerConnection({ iceServers });
  audioSender = peer.addTransceiver("audio", { direction: "sendrecv" }).sender;
  if (callMode === "video") {
    videoSender = peer.addTransceiver("video", { direction: "sendrecv" }).sender;
  }
  peer.ontrack = (event) => {
    const stream = event.streams[0] || new MediaStream([event.track]);
    if (event.track.kind === "video" && remoteVideo) {
      remoteVideo.srcObject = stream;
      placeholder.hidden = true;
    }
    if (remoteAudio) {
      remoteAudio.srcObject = stream;
      remoteAudio.play().catch(() => {});
    }
  };
  peer.onconnectionstatechange = () => {
    if (peer.connectionState === "connected") {
      callStatus.textContent = `Connected with ${remoteName}`;
    } else if (peer.connectionState === "disconnected") {
      callStatus.textContent = `Connection to ${remoteName} is unstable…`;
    } else if (peer.connectionState === "failed") {
      callStatus.textContent = "Call connection failed. Check network or TURN settings.";
    }
  };
  peer.onicecandidate = async (event) => {
    if (!event.candidate) return;
    try {
      await postCallUpdate({
        action: "signal",
        type: "candidate",
        payload: event.candidate.toJSON(),
      });
    } catch (error) {
      showError(error.message);
    }
  };
  return peer;
}

async function flushCandidates() {
  if (!peer || !remoteDescriptionSet) return;
  for (const candidate of pendingCandidates) {
    await peer.addIceCandidate(candidate);
  }
  pendingCandidates = [];
}

async function processSignal(signal) {
  const connection = await ensurePeer();
  if (signal.type === "offer" && !isCaller) {
    await connection.setRemoteDescription(signal.payload);
    remoteDescriptionSet = true;
    await flushCandidates();
    const answer = await connection.createAnswer();
    await connection.setLocalDescription(answer);
    await postCallUpdate({
      action: "signal",
      type: "answer",
      payload: connection.localDescription.toJSON(),
    });
  } else if (signal.type === "answer" && isCaller) {
    await connection.setRemoteDescription(signal.payload);
    remoteDescriptionSet = true;
    await flushCandidates();
  } else if (signal.type === "candidate") {
    if (remoteDescriptionSet) {
      await connection.addIceCandidate(signal.payload);
    } else {
      pendingCandidates.push(signal.payload);
    }
  }
}

async function maybeCreateOffer() {
  if (!isCaller || !callerReady || !calleeReady || offerSent) return;
  const connection = await ensurePeer();
  const offer = await connection.createOffer();
  await connection.setLocalDescription(offer);
  await postCallUpdate({
    action: "signal",
    type: "offer",
    payload: connection.localDescription.toJSON(),
  });
  offerSent = true;
  callStatus.textContent = `Connecting to ${remoteName}…`;
}

async function markReady() {
  if (localReady) return;
  await postCallUpdate({ action: "ready" });
  localReady = true;
}

async function enableMicrophone() {
  showError("");
  let acquiredStream = null;
  let track = null;
  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Microphone access requires HTTPS or localhost.");
    }
    acquiredStream = await navigator.mediaDevices.getUserMedia({
      audio: true,
      video: false,
    });
    track = acquiredStream.getAudioTracks()[0];
    localStream ||= new MediaStream();
    localStream.addTrack(track);
    await ensurePeer();
    await audioSender.replaceTrack(track);
    await markReady();
    document.querySelector('[data-action="enable-mic"]').hidden = true;
    document.querySelector('[data-action="toggle-mic"]').hidden = false;
    callStatus.textContent = "Your microphone is on. You control it.";
  } catch (error) {
    showError(
      error.name === "NotAllowedError"
        ? "Allow access to your own microphone to enable it."
        : error.message || "Could not start your microphone.",
    );
    acquiredStream?.getTracks().forEach((deviceTrack) => deviceTrack.stop());
    if (track) localStream?.removeTrack(track);
    if (localStream && localStream.getTracks().length === 0) localStream = null;
  }
}

async function enableCamera() {
  showError("");
  let acquiredStream = null;
  let track = null;
  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Camera access requires HTTPS or localhost.");
    }
    acquiredStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: true,
    });
    track = acquiredStream.getVideoTracks()[0];
    localStream ||= new MediaStream();
    localStream.addTrack(track);
    await ensurePeer();
    await videoSender.replaceTrack(track);
    await markReady();
    localVideo.srcObject = localStream;
    localVideo.hidden = false;
    document.querySelector('[data-action="enable-camera"]').hidden = true;
    document.querySelector('[data-action="toggle-camera"]').hidden = false;
    callStatus.textContent = "Your camera is on. You control it.";
  } catch (error) {
    showError(
      error.name === "NotAllowedError"
        ? "Allow access to your own camera to enable it."
        : error.message || "Could not start your camera.",
    );
    acquiredStream?.getTracks().forEach((deviceTrack) => deviceTrack.stop());
    if (track) localStream?.removeTrack(track);
    if (localStream && localStream.getTracks().length === 0) localStream = null;
  }
}

async function pollCall() {
  if (pollActive) return;
  pollActive = true;
  try {
    const response = await fetch(`${callApiUrl}?after=${latestSignalId}`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    const state = await response.json();
    if (!response.ok) throw new Error(state.error || "Could not check call status.");
    callState = state.status;
    callerReady = state.caller_ready;
    calleeReady = state.callee_ready;

    if (callState === "ringing") {
      callStatus.textContent = isIncoming
        ? `Incoming ${callMode} call from ${remoteName}`
        : `Calling ${remoteName}…`;
    } else if (callState === "accepted") {
      const microphoneButton = document.querySelector('[data-action="enable-mic"]');
      if (microphoneButton && !localStream?.getAudioTracks().length) {
        microphoneButton.hidden = false;
      }
      const cameraButton = document.querySelector('[data-action="enable-camera"]');
      if (cameraButton && !localStream?.getVideoTracks().length) {
        cameraButton.hidden = false;
      }
      await maybeCreateOffer();
      if (callerReady && calleeReady && !offerSent && !isCaller) {
        callStatus.textContent = "Connected · your devices are controlled by you";
      }
    } else {
      callStatus.textContent = callState === "declined" ? "Call declined" : "Call ended";
      stopLocalDevices();
      actions.querySelectorAll("button").forEach((button) => {
        button.hidden = true;
      });
    }

    for (const signal of state.signals) {
      latestSignalId = Math.max(latestSignalId, signal.id);
      await processSignal(signal);
    }
    if (callerReady && calleeReady && callState === "accepted") {
      callStatus.textContent = peer?.connectionState === "connected"
        ? `Connected with ${remoteName}`
        : `Connecting to ${remoteName}…`;
    }
  } catch (error) {
    showError(error.message);
  } finally {
    pollActive = false;
  }
}

actions.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  showError("");
  try {
    if (button.dataset.action === "accept") {
      await postCallUpdate({ action: "accept" });
      button.hidden = true;
      document.querySelector('[data-action="decline"]').hidden = true;
    } else if (button.dataset.action === "decline") {
      await postCallUpdate({ action: "decline" });
      window.location.assign(friendsUrl);
    } else if (button.dataset.action === "enable-mic") {
      await enableMicrophone();
    } else if (button.dataset.action === "enable-camera") {
      await enableCamera();
    } else if (button.dataset.action === "toggle-mic") {
      const track = localStream?.getAudioTracks()[0];
      if (track) {
        track.enabled = !track.enabled;
        button.textContent = track.enabled ? "🎙 Mute microphone" : "🎙 Unmute microphone";
        button.setAttribute("aria-pressed", String(track.enabled));
      }
    } else if (button.dataset.action === "toggle-camera") {
      const track = localStream?.getVideoTracks()[0];
      if (track) {
        track.enabled = !track.enabled;
        button.textContent = track.enabled ? "📷 Turn camera off" : "📷 Turn camera on";
        button.setAttribute("aria-pressed", String(track.enabled));
      }
    } else if (button.dataset.action === "end") {
      await postCallUpdate({ action: "end" });
      stopLocalDevices();
      window.location.assign(friendsUrl);
    }
  } catch (error) {
    showError(error.message);
  }
});

pollCall();
window.setInterval(() => pollCall(), 1000);
window.addEventListener("beforeunload", stopLocalDevices);
