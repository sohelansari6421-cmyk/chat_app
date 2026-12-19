const roomCallPanel = document.querySelector("#room-call-panel");
const roomCallUrl = document.body.dataset.roomCallUrl;
const roomCallMode = document.body.dataset.roomType;
const roomCallUserId = Number(document.body.dataset.userId);
const roomCallStatus = roomCallPanel.querySelector(".room-call-status");
const roomCallError = roomCallPanel.querySelector(".room-call-error");
const roomCallParticipants = roomCallPanel.querySelector(".room-call-participants");
const roomCallControls = roomCallPanel.querySelector(".room-call-controls");
const roomCallJoinButton = roomCallPanel.querySelector('[data-room-call-action="join"]');
const roomCallLeaveButton = roomCallPanel.querySelector('[data-room-call-action="leave"]');
const roomCallCsrfToken = document.querySelector(
  ".room-chat-composer [name=csrfmiddlewaretoken]",
).value;
const roomCallIceServers = JSON.parse(
  document.querySelector("#room-ice-servers").textContent,
);

const roomCallPeers = new Map();
const roomCallTiles = new Map();
let roomCallId = null;
let roomCallJoined = false;
let roomCallLocalStream = null;
let roomCallLastSignalId = 0;
let roomCallPollActive = false;

function showRoomCallError(message) {
  roomCallError.textContent = message;
  roomCallError.hidden = !message;
}

function roomCallTile(userId, name) {
  let tile = roomCallTiles.get(userId);
  if (tile) {
    tile.name.textContent = name;
    return tile;
  }

  const element = document.createElement("div");
  element.className = "room-call-tile";
  const nameElement = document.createElement("strong");
  nameElement.textContent = name;
  const video = document.createElement("video");
  video.autoplay = true;
  video.playsInline = true;
  video.muted = userId === roomCallUserId;
  const audio = document.createElement("audio");
  audio.autoplay = true;
  audio.hidden = true;
  const tileState = { element, name: nameElement, video, audio };
  if (roomCallMode === "video") element.append(video);
  element.append(nameElement, audio);
  roomCallParticipants.append(element);
  roomCallTiles.set(userId, tileState);
  return tileState;
}

async function postRoomCall(payload) {
  const response = await fetch(roomCallUrl, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": roomCallCsrfToken,
    },
    body: JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Could not update the room call.");
  return result;
}

function updateRoomCallControls() {
  roomCallJoinButton.hidden = roomCallJoined;
  roomCallLeaveButton.hidden = !roomCallJoined;
  roomCallControls.hidden = !roomCallJoined;
}

function closeRoomCallPeer(userId) {
  const connection = roomCallPeers.get(userId);
  if (connection) {
    connection.close();
    roomCallPeers.delete(userId);
  }
  const tile = roomCallTiles.get(userId);
  if (tile) {
    tile.element.remove();
    roomCallTiles.delete(userId);
  }
}

function closeAllRoomCallPeers() {
  for (const userId of [...roomCallPeers.keys()]) closeRoomCallPeer(userId);
  for (const [userId, tile] of roomCallTiles) {
    if (userId !== roomCallUserId) tile.element.remove();
  }
  for (const userId of [...roomCallTiles.keys()]) {
    if (userId !== roomCallUserId) roomCallTiles.delete(userId);
  }
}

function stopRoomCallDevices() {
  roomCallLocalStream?.getTracks().forEach((track) => track.stop());
  roomCallLocalStream = null;
  const localTile = roomCallTiles.get(roomCallUserId);
  if (localTile) localTile.video.srcObject = null;
  roomCallPanel.querySelector('[data-room-call-action="enable-mic"]').hidden = false;
  roomCallPanel.querySelector('[data-room-call-action="toggle-mic"]').hidden = true;
  const cameraButton = roomCallPanel.querySelector('[data-room-call-action="enable-camera"]');
  if (cameraButton) cameraButton.hidden = false;
  const cameraToggle = roomCallPanel.querySelector('[data-room-call-action="toggle-camera"]');
  if (cameraToggle) cameraToggle.hidden = true;
}

async function sendRoomCallSignal(userId, type, payload) {
  await postRoomCall({
    action: "signal",
    call_id: roomCallId,
    recipient_id: userId,
    type,
    payload,
  });
}

async function ensureRoomCallPeer(participant) {
  if (roomCallPeers.has(participant.id)) return roomCallPeers.get(participant.id);
  const connection = new RTCPeerConnection({ iceServers: roomCallIceServers });
  const audioSender = connection.addTransceiver("audio", { direction: "sendrecv" }).sender;
  const videoSender = roomCallMode === "video"
    ? connection.addTransceiver("video", { direction: "sendrecv" }).sender
    : null;
  const tile = roomCallTile(participant.id, participant.name);
  const remoteStream = new MediaStream();
  const peerState = {
    connection,
    audioSender,
    videoSender,
    remoteStream,
    remoteDescriptionSet: false,
    pendingCandidates: [],
    offerSent: false,
  };
  roomCallPeers.set(participant.id, peerState);

  if (roomCallLocalStream) {
    const audioTrack = roomCallLocalStream.getAudioTracks()[0];
    const videoTrack = roomCallLocalStream.getVideoTracks()[0];
    if (audioTrack) await audioSender.replaceTrack(audioTrack);
    if (videoTrack && videoSender) await videoSender.replaceTrack(videoTrack);
  }

  connection.ontrack = (event) => {
    if (!remoteStream.getTracks().some((track) => track.id === event.track.id)) {
      remoteStream.addTrack(event.track);
    }
    tile.audio.srcObject = remoteStream;
    tile.audio.play().catch(() => {});
    if (event.track.kind === "video") tile.video.srcObject = remoteStream;
  };
  connection.onconnectionstatechange = () => {
    if (connection.connectionState === "connected") {
      roomCallStatus.textContent = `Connected with ${participant.name}.`;
    } else if (connection.connectionState === "disconnected") {
      roomCallStatus.textContent = `Connection to ${participant.name} is unstable…`;
    } else if (connection.connectionState === "failed") {
      showRoomCallError(
        `Could not connect to ${participant.name}. Check network or TURN settings.`,
      );
    }
  };
  connection.onicecandidate = async (event) => {
    if (!event.candidate) return;
    try {
      await sendRoomCallSignal(
        participant.id,
        "candidate",
        event.candidate.toJSON(),
      );
    } catch (error) {
      showRoomCallError(error.message);
    }
  };
  if (roomCallUserId < participant.id) {
    const offer = await connection.createOffer();
    await connection.setLocalDescription(offer);
    await sendRoomCallSignal(
      participant.id,
      "offer",
      connection.localDescription.toJSON(),
    );
    peerState.offerSent = true;
  }
  return peerState;
}

async function flushRoomCallCandidates(peerState) {
  for (const candidate of peerState.pendingCandidates) {
    await peerState.connection.addIceCandidate(candidate);
  }
  peerState.pendingCandidates = [];
}

async function processRoomCallSignal(signal, participantsById) {
  const participant = participantsById.get(signal.sender_id);
  if (!participant) return;
  const peerState = await ensureRoomCallPeer(participant);
  if (signal.type === "offer") {
    await peerState.connection.setRemoteDescription(signal.payload);
    peerState.remoteDescriptionSet = true;
    await flushRoomCallCandidates(peerState);
    const answer = await peerState.connection.createAnswer();
    await peerState.connection.setLocalDescription(answer);
    await sendRoomCallSignal(
      participant.id,
      "answer",
      peerState.connection.localDescription.toJSON(),
    );
  } else if (signal.type === "answer" && roomCallUserId < participant.id) {
    await peerState.connection.setRemoteDescription(signal.payload);
    peerState.remoteDescriptionSet = true;
    await flushRoomCallCandidates(peerState);
  } else if (signal.type === "candidate") {
    if (peerState.remoteDescriptionSet) {
      await peerState.connection.addIceCandidate(signal.payload);
    } else {
      peerState.pendingCandidates.push(signal.payload);
    }
  }
}

async function updateRoomCallParticipants(participants) {
  const participantsById = new Map(participants.map((participant) => [participant.id, participant]));
  for (const participant of participants) {
    roomCallTile(participant.id, participant.name);
    if (roomCallJoined && participant.id !== roomCallUserId) {
      await ensureRoomCallPeer(participant);
    }
  }
  for (const userId of [...roomCallTiles.keys()]) {
    if (!participantsById.has(userId)) closeRoomCallPeer(userId);
  }
  return participantsById;
}

async function pollRoomCall() {
  if (roomCallPollActive) return;
  roomCallPollActive = true;
  try {
    const response = await fetch(
      `${roomCallUrl}?after=${roomCallLastSignalId}`,
      { credentials: "same-origin", headers: { Accept: "application/json" } },
    );
    const state = await response.json();
    if (!response.ok) throw new Error(state.error || "Could not check the room call.");

    if (roomCallJoined && state.call_id !== roomCallId) {
      roomCallJoined = false;
      roomCallId = null;
      closeAllRoomCallPeers();
      stopRoomCallDevices();
      updateRoomCallControls();
      roomCallStatus.textContent = "The room call ended.";
    } else if (!roomCallJoined) {
      roomCallStatus.textContent = state.call_id
        ? `${state.participants.length} participant${state.participants.length === 1 ? "" : "s"} in the call. Join when ready.`
        : "No active call. Join to start one.";
    } else {
      roomCallStatus.textContent = `${state.participants.length} participant${state.participants.length === 1 ? "" : "s"} in the call.`;
    }

    const participantsById = await updateRoomCallParticipants(state.participants);
    if (roomCallJoined) {
      for (const signal of state.signals) {
        roomCallLastSignalId = Math.max(roomCallLastSignalId, signal.id);
        await processRoomCallSignal(signal, participantsById);
      }
    } else {
      for (const signal of state.signals) {
        roomCallLastSignalId = Math.max(roomCallLastSignalId, signal.id);
      }
    }
  } catch (error) {
    showRoomCallError(error.message);
  } finally {
    roomCallPollActive = false;
  }
}

async function enableRoomMicrophone() {
  showRoomCallError("");
  let acquiredStream = null;
  let track = null;
  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Microphone access requires HTTPS or localhost.");
    }
    acquiredStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    track = acquiredStream.getAudioTracks()[0];
    roomCallLocalStream ||= new MediaStream();
    roomCallLocalStream.addTrack(track);
    for (const peerState of roomCallPeers.values()) {
      await peerState.audioSender.replaceTrack(track);
    }
    roomCallPanel.querySelector('[data-room-call-action="enable-mic"]').hidden = true;
    roomCallPanel.querySelector('[data-room-call-action="toggle-mic"]').hidden = false;
    roomCallStatus.textContent = "Your microphone is on. You control it.";
  } catch (error) {
    acquiredStream?.getTracks().forEach((deviceTrack) => deviceTrack.stop());
    if (track) roomCallLocalStream?.removeTrack(track);
    if (roomCallLocalStream && roomCallLocalStream.getTracks().length === 0) {
      roomCallLocalStream = null;
    }
    showRoomCallError(
      error.name === "NotAllowedError"
        ? "Allow access to your own microphone to enable it."
        : error.message || "Could not start your microphone.",
    );
  }
}

async function enableRoomCamera() {
  showRoomCallError("");
  let acquiredStream = null;
  let track = null;
  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Camera access requires HTTPS or localhost.");
    }
    acquiredStream = await navigator.mediaDevices.getUserMedia({ audio: false, video: true });
    track = acquiredStream.getVideoTracks()[0];
    roomCallLocalStream ||= new MediaStream();
    roomCallLocalStream.addTrack(track);
    for (const peerState of roomCallPeers.values()) {
      if (peerState.videoSender) await peerState.videoSender.replaceTrack(track);
    }
    const localTile = roomCallTile(roomCallUserId, "You");
    localTile.video.srcObject = roomCallLocalStream;
    roomCallPanel.querySelector('[data-room-call-action="enable-camera"]').hidden = true;
    roomCallPanel.querySelector('[data-room-call-action="toggle-camera"]').hidden = false;
    roomCallStatus.textContent = "Your camera is on. You control it.";
  } catch (error) {
    acquiredStream?.getTracks().forEach((deviceTrack) => deviceTrack.stop());
    if (track) roomCallLocalStream?.removeTrack(track);
    if (roomCallLocalStream && roomCallLocalStream.getTracks().length === 0) {
      roomCallLocalStream = null;
    }
    showRoomCallError(
      error.name === "NotAllowedError"
        ? "Allow access to your own camera to enable it."
        : error.message || "Could not start your camera.",
    );
  }
}

roomCallPanel.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-room-call-action]");
  if (!button) return;
  const action = button.dataset.roomCallAction;
  showRoomCallError("");
  try {
    if (action === "join") {
      const result = await postRoomCall({ action: "join" });
      roomCallId = result.call_id;
      roomCallJoined = true;
      roomCallLastSignalId = 0;
      updateRoomCallControls();
      roomCallStatus.textContent = "You joined. Enable your own devices when ready.";
      await pollRoomCall();
    } else if (action === "leave") {
      await postRoomCall({ action: "leave" });
      roomCallJoined = false;
      roomCallId = null;
      closeAllRoomCallPeers();
      stopRoomCallDevices();
      updateRoomCallControls();
      await pollRoomCall();
    } else if (action === "enable-mic") {
      await enableRoomMicrophone();
    } else if (action === "enable-camera") {
      await enableRoomCamera();
    } else if (action === "toggle-mic") {
      const track = roomCallLocalStream?.getAudioTracks()[0];
      if (track) {
        track.enabled = !track.enabled;
        button.textContent = track.enabled ? "Mute my microphone" : "Unmute my microphone";
      }
    } else if (action === "toggle-camera") {
      const track = roomCallLocalStream?.getVideoTracks()[0];
      if (track) {
        track.enabled = !track.enabled;
        button.textContent = track.enabled ? "Turn my camera off" : "Turn my camera on";
      }
    }
  } catch (error) {
    showRoomCallError(error.message);
  }
});

pollRoomCall();
window.setInterval(() => pollRoomCall(), 1000);
window.addEventListener("pagehide", () => {
  stopRoomCallDevices();
  closeAllRoomCallPeers();
});
