// C10: het seizoensplaatje delen. Alleen waar de telefoon bestanden kan
// delen; anders blijft de knop verborgen en is er Bewaren. Het plaatje wordt
// vooraf opgehaald: Safari staat delen alleen toe direct na de tik, niet na
// een wachttijd.
(() => {
  const button = document.querySelector("[data-share-image]");
  if (!button || !navigator.canShare || !window.File) return;
  const probe = new File([new Uint8Array([137, 80, 78, 71])], "x.png", { type: "image/png" });
  if (!navigator.canShare({ files: [probe] })) return;
  const feedback = button.parentElement.querySelector(".inline-feedback");
  let file = null;
  fetch(button.dataset.shareImage, { credentials: "same-origin" })
    .then(response => (response.ok ? response.blob() : Promise.reject(new Error("niet geladen"))))
    .then(blob => {
      file = new File([blob], "mijn-seizoen.png", { type: "image/png" });
      button.hidden = false;
    })
    .catch(() => {});
  button.addEventListener("click", () => {
    if (!file) return;
    navigator.share({ files: [file], text: button.dataset.shareText || "" }).catch(error => {
      if (error.name !== "AbortError" && feedback) {
        feedback.textContent = "Delen lukte niet. Gebruik Bewaren.";
        feedback.classList.add("error");
      }
    });
  });
})();
