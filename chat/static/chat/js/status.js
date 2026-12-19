const storyDialog = document.querySelector("[data-story-dialog]");
const openStoryButton = document.querySelector("[data-open-story-dialog]");
const closeStoryButton = document.querySelector("[data-close-story-dialog]");
const storyMediaInput = storyDialog?.querySelector('input[type="file"]');
const mediaPreview = storyDialog?.querySelector("[data-media-preview]");
let previewUrl = "";

openStoryButton?.addEventListener("click", () => storyDialog.showModal());
closeStoryButton?.addEventListener("click", () => storyDialog.close());

storyDialog?.addEventListener("click", (event) => {
  if (event.target === storyDialog) storyDialog.close();
});

storyMediaInput?.addEventListener("change", () => {
  const file = storyMediaInput.files?.[0];
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  mediaPreview.replaceChildren();

  if (!file) {
    mediaPreview.hidden = true;
    previewUrl = "";
    return;
  }

  previewUrl = URL.createObjectURL(file);
  const preview = document.createElement(
    file.type.startsWith("video/") ? "video" : "img",
  );
  preview.src = previewUrl;
  if (preview instanceof HTMLVideoElement) {
    preview.controls = true;
  } else {
    preview.alt = "Selected story preview";
  }
  mediaPreview.append(preview);
  mediaPreview.hidden = false;
});

storyDialog?.addEventListener("close", () => {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = "";
  mediaPreview?.replaceChildren();
  if (mediaPreview) mediaPreview.hidden = true;
  if (storyMediaInput) storyMediaInput.value = "";
});
