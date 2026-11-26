/* Foto's bij een taak: verklein ze op het toestel en verstuur direct.

   Een telefoonfoto is al snel 5 MB; op festivalwifi duurt dat lang. De browser
   verkleint de foto daarom tot hoogstens 1600 px voordat hij wordt verstuurd.
   De server verkleint en controleert daarna nog een keer, dus lukt het
   verkleinen hier niet, dan gaat het origineel mee. Zonder JavaScript werkt
   het formulier ook: dan blijft de knop Toevoegen staan. */
(function () {
  "use strict";
  var MAX_SIDE = 1600;

  function shrink(file) {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || !window.createImageBitmap) {
      return Promise.resolve(file);
    }
    return createImageBitmap(file, { imageOrientation: "from-image" }).then(function (bitmap) {
      var scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
      if (scale === 1 && file.size < 1024 * 1024) {
        return file;
      }
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return new Promise(function (resolve) {
        canvas.toBlob(function (blob) {
          if (!blob || blob.size >= file.size) {
            resolve(file);
            return;
          }
          var name = file.name.replace(/\.[^.]+$/, "") + ".jpg";
          resolve(new File([blob], name, { type: "image/jpeg" }));
        }, "image/jpeg", 0.85);
      });
    }).catch(function () { return file; });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-upload-fallback]").forEach(function (button) {
      button.hidden = true;
    });
  });

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (!input.matches || !input.matches("input[data-photo-upload]") || !input.files.length) {
      return;
    }
    var form = input.form;
    var status = form.querySelector("[data-upload-status]");
    if (status) {
      status.textContent = "Bezig met toevoegen…";
    }
    Promise.all(Array.prototype.map.call(input.files, shrink)).then(function (files) {
      try {
        var transfer = new DataTransfer();
        files.forEach(function (file) { transfer.items.add(file); });
        input.files = transfer.files;
      } catch (error) {
        /* Oudere browser: de originelen blijven in het veld staan. */
      }
      form.submit();
    });
  });
})();
