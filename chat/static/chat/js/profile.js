const shareProfileButton = document.querySelector("[data-share-profile]");
const shareStatus = document.querySelector("[data-share-status]");
const shareLink = document.querySelector("[data-share-link]");
const profileEditForm = document.querySelector("[data-profile-edit-form]");

if (profileEditForm) {
  const displayNameInput = profileEditForm.querySelector('input[name="display_name"]');
  const avatarInput = profileEditForm.querySelector('input[name="avatar"]');
  const saveProfileButton = profileEditForm.querySelector("[data-save-profile]");
  const savedDisplayName = displayNameInput.value;
  const hasFormErrors = profileEditForm.dataset.hasErrors === "true";

  const updateSaveButtonVisibility = () => {
    const hasChanges =
      displayNameInput.value.trim() !== savedDisplayName ||
      avatarInput.files.length > 0;
    saveProfileButton.hidden = !hasChanges && !hasFormErrors;
  };

  displayNameInput.addEventListener("input", updateSaveButtonVisibility);
  avatarInput.addEventListener("change", updateSaveButtonVisibility);
  updateSaveButtonVisibility();
}

shareProfileButton?.addEventListener("click", async () => {
  const url = shareProfileButton.dataset.profileUrl;
  if (!url) {
    shareStatus.textContent = "The profile link is unavailable.";
    return;
  }

  try {
    if (navigator.share) {
      await navigator.share({ title: "Chat app profile", url });
      shareStatus.textContent = "Profile shared.";
    } else if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(url);
      shareStatus.textContent = "Profile link copied.";
    } else {
      throw new Error("Clipboard sharing is unavailable.");
    }
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return;
    shareLink.value = url;
    shareLink.hidden = false;
    shareLink.focus();
    shareLink.select();
    shareStatus.textContent = "Copy the selected profile link to share it.";
  }
});
