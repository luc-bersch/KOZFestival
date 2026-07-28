# Changelog

## [Infrastructuur] — 2026-07-28

Alle vier de projecten op deze host zijn gelijkgetrokken in bediening en
deployment. Wat er in dit project veranderde:

- **Ingress via SWAG.** De app publiceert geen hostpoort meer en hangt aan het
  gedeelde netwerk `data_default`. De proxy-conf in `deploy/swag/` is leidend;
  het label staat op `swag=disable` omdat swag-auto-proxy anders een eigen conf
  genereert die nginx eerder laadt, waardoor de handgeschreven versie stil
  genegeerd wordt. Plaatsen met `make swag`.
- **Eigen TLS-profiel** naast de proxy-conf, zodat de security-headers van de
  applicatie niet door SWAGs algemene profiel worden overschreven.
- **`/healthz`** als uniform health-pad in alle vier de projecten, met een 404
  op de proxy zodat de probe niet vanaf internet te bevragen is.
- **Databases op een eigen netwerk**, niet op `data_default`: daar draaien
  tientallen andere containers.
- **`make`-targets** met overal dezelfde namen: `up`, `down`, `ps`, `logs`,
  `gate`, `hooks`, `backup`, `restore`, `swag`, `deploy`.
- **`scripts/gate.sh` + pre-push hook.** Deze repo heeft geen remote, dus de
  GitHub-workflows draaien nergens; de hook is de enige plek waar de poort
  daadwerkelijk afgaat.
- **Logrotatie** via de `local`-driver met dezelfde grenzen als de andere
  projecten, en base-images op digest gepind.

- **`TRUSTED_PROXY_IPS`** wijst nu naar het adres van SWAG op het gedeelde
  netwerk in plaats van de gateway van de eigen bridge; anders telde Django het
  proxy-IP als client-IP en viel iedereen in dezelfde rate-limit-bucket.

