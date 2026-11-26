(() => {
  const dialog = document.getElementById("qr-scanner-dialog");
  if (!dialog) return;

  const video = dialog.querySelector("[data-qr-camera]");
  const stage = dialog.querySelector("[data-qr-camera-stage]");
  const placeholder = dialog.querySelector("[data-qr-camera-placeholder]");
  const status = dialog.querySelector("[data-qr-scanner-status]");
  const flashButton = dialog.querySelector("[data-qr-flash]");
  const retryButton = dialog.querySelector("[data-qr-retry]");
  const photoInput = dialog.querySelector("[data-qr-photo]");
  const scanPath = dialog.dataset.qrScanPath;
  let scanner = null;
  let resultPending = false;
  let lastInvalidResult = "";

  const setStatus = (message, type = "") => {
    status.textContent = message;
    status.classList.toggle("is-error", type === "error");
    status.classList.toggle("is-success", type === "success");
  };

  const safeScanUrl = value => {
    if (typeof value !== "string" || value.length > 2048) return null;
    try {
      const url = new URL(value, window.location.origin);
      const codes = url.searchParams.getAll("code");
      if (
        url.origin !== window.location.origin
        || url.pathname !== scanPath
        || codes.length !== 1
        || !codes[0]
        || codes[0].length > 1024
        || url.username
        || url.password
      ) {
        return null;
      }
      return `${scanPath}?code=${encodeURIComponent(codes[0])}`;
    } catch (_) {
      return null;
    }
  };

  const stopScanner = () => {
    if (!scanner) return;
    scanner.destroy();
    scanner = null;
    flashButton.hidden = true;
    flashButton.textContent = "Zaklamp aan";
  };

  const acceptResult = async result => {
    if (resultPending) return;
    const value = typeof result === "string" ? result : result?.data;
    const destination = safeScanUrl(value);
    if (!destination) {
      if (value && value !== lastInvalidResult) {
        lastInvalidResult = value;
        setStatus("Dit is geen geldige QR-code van KOZ Festival.", "error");
      }
      return;
    }
    resultPending = true;
    setStatus("QR-code gevonden. Even geduld…", "success");
    stage.classList.add("is-success");
    retryButton.hidden = true;
    if (scanner) await scanner.pause(true);
    window.setTimeout(() => window.location.assign(destination), 180);
  };

  const cameraErrorMessage = error => {
    const name = error?.name || "";
    if (name === "NotAllowedError" || name === "SecurityError") {
      return "Cameratoegang is geweigerd. Sta de camera toe in je browserinstellingen of kies een QR-foto.";
    }
    if (name === "NotReadableError") {
      return "De camera is al in gebruik door een andere app. Sluit die app en probeer opnieuw.";
    }
    if (name === "NotFoundError" || name === "OverconstrainedError") {
      return "Op dit toestel is geen geschikte camera gevonden. Kies eventueel een QR-foto.";
    }
    return "De camera kon niet worden gestart. Controleer de cameratoegang of kies een QR-foto.";
  };

  const createScanner = () => new window.QrScanner(
    video,
    acceptResult,
    {
      preferredCamera: "environment",
      maxScansPerSecond: 12,
      returnDetailedScanResult: true,
      highlightScanRegion: false,
      highlightCodeOutline: false,
      onDecodeError: error => {
        if (error !== window.QrScanner.NO_QR_CODE_FOUND) {
          console.warn("QR-code kon niet worden gelezen.", error);
        }
      },
    },
  );

  const startScanner = async () => {
    stopScanner();
    resultPending = false;
    lastInvalidResult = "";
    stage.classList.remove("is-active", "is-success", "is-unavailable");
    placeholder.hidden = false;
    retryButton.hidden = true;
    photoInput.value = "";
    setStatus("Geef cameratoegang en houd de code binnen het kader.");

    if (!window.QrScanner || !navigator.mediaDevices?.getUserMedia) {
      setStatus(
        "Deze browser kan de camera niet rechtstreeks openen. Kies een QR-foto of gebruik de gewone camera-app.",
        "error",
      );
      placeholder.querySelector("span").textContent = "Camera niet beschikbaar";
      // Geen scanlijn zonder camera: die suggereert dat er gescand wordt (UI-FB-27).
      stage.classList.add("is-unavailable");
      retryButton.hidden = false;
      return;
    }

    scanner = createScanner();
    try {
      await scanner.start();
      if (!dialog.open || resultPending) return;
      stage.classList.add("is-active");
      placeholder.hidden = true;
      setStatus("Houd de volledige QR-code rustig binnen het kader.");
      flashButton.hidden = !(await scanner.hasFlash());
    } catch (error) {
      stopScanner();
      placeholder.querySelector("span").textContent = "Camera niet beschikbaar";
      // Geen scanlijn zonder camera: die suggereert dat er gescand wordt (UI-FB-27).
      stage.classList.add("is-unavailable");
      setStatus(cameraErrorMessage(error), "error");
      retryButton.hidden = false;
    }
  };

  const openScanner = () => {
    if (!dialog.open) dialog.showModal();
    startScanner();
  };

  const closeScanner = () => {
    stopScanner();
    resultPending = false;
    stage.classList.remove("is-active", "is-success");
    if (dialog.open) dialog.close();
  };

  document.addEventListener("click", event => {
    if (event.target.closest("[data-qr-scanner-open]")) openScanner();
    if (event.target.closest("[data-qr-scanner-close]")) closeScanner();
  });

  dialog.addEventListener("close", stopScanner);
  dialog.addEventListener("click", event => {
    if (event.target === dialog) closeScanner();
  });

  retryButton.addEventListener("click", startScanner);

  flashButton.addEventListener("click", async () => {
    if (!scanner) return;
    try {
      await scanner.toggleFlash();
      flashButton.textContent = scanner.isFlashOn() ? "Zaklamp uit" : "Zaklamp aan";
    } catch (_) {
      flashButton.hidden = true;
      setStatus("De zaklamp kan op dit toestel niet worden bediend.", "error");
    }
  });

  photoInput.addEventListener("change", async () => {
    const [file] = photoInput.files || [];
    if (!file || resultPending || !window.QrScanner) return;
    stopScanner();
    placeholder.hidden = false;
    placeholder.querySelector("span").textContent = "QR-foto wordt gelezen…";
    setStatus("QR-foto wordt veilig op dit toestel gelezen.");
    try {
      const result = await window.QrScanner.scanImage(file, {
        returnDetailedScanResult: true,
      });
      await acceptResult(result);
    } catch (_) {
      placeholder.querySelector("span").textContent = "Geen QR-code gevonden";
      setStatus("In deze foto is geen QR-code gevonden. Kies een andere foto of probeer de camera opnieuw.", "error");
      retryButton.hidden = false;
    }
  });
})();
