/* Afdrukknop op de borden en de stempelkaart (geen inline script: strikte CSP). */
document.addEventListener("click", event => {
  if (event.target.closest("[data-print]")) window.print();
});
