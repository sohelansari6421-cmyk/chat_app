const roomDialog = document.querySelector(".room-dialog");
const openRoomButton = document.querySelector("[data-open-room-dialog]");
const closeRoomButton = document.querySelector("[data-close-room-dialog]");

openRoomButton.addEventListener("click", () => roomDialog.showModal());
closeRoomButton.addEventListener("click", () => roomDialog.close());

roomDialog.addEventListener("click", (event) => {
  if (event.target === roomDialog) roomDialog.close();
});
