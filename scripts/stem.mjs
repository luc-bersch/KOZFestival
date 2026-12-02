// Spreekt de zinnen van de speurtocht in met Piper (stem "pim", nl_NL, CC0)
// en zet ze als mp3 in bezoekers/static/bezoekers/stem/.
//
//   node scripts/stem.mjs [adres-van-het-inhoudspakket]
//
// Teksten: de zinnen van de robot (LINES in kids.js, tussen STEM-BEGIN en
// STEM-END) en de uitleg, opdrachten en hints uit het live pakket (standaard
// https://app.koz-festival.nl/api/inhoud.json). Alleen wat nog geen bestand
// heeft wordt ingesproken; bestanden die nergens meer bij horen gaan weg.
// Daarna committen en uitrollen. Draait Piper in Docker (python:3.13-slim).
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const OUT = path.join(ROOT, "bezoekers", "static", "bezoekers", "stem");
const SOURCE = process.argv[2] || "https://app.koz-festival.nl/api/inhoud.json";

const key = text => createHash("sha256").update(`koz-stem2:${text.trim()}`).digest("hex").slice(0, 16);

const kids = fs.readFileSync(path.join(ROOT, "bezoekers", "static", "bezoekers", "kids.js"), "utf8");
const block = /\/\/ STEM-BEGIN\s*const LINES = (\{[\s\S]*?\});\s*\/\/ STEM-END/.exec(kids);
if (!block) throw new Error("LINES niet gevonden in kids.js");
const lines = Function(`"use strict"; return (${block[1]});`)();

const texts = new Set(Object.values(lines));
const data = await (await fetch(SOURCE)).json();
// Zonder speurtocht in het pakket (app dicht, niet zichtbaar) niets weggooien.
if (!data.hunt) throw new Error("Geen speurtocht in " + SOURCE + "; niets gedaan.");
{
  texts.add(data.hunt.intro);
  for (const post of data.hunt.posts) for (const task of Object.values(post.tasks)) { texts.add(task.prompt); texts.add(task.hint); }
}
const wanted = new Map([...texts].filter(t => t && t.trim()).map(t => [key(t), t.trim()]));

fs.mkdirSync(OUT, { recursive: true });
for (const file of fs.readdirSync(OUT)) {
  if (file.endsWith(".mp3") && !wanted.has(file.slice(0, -4))) {
    fs.unlinkSync(path.join(OUT, file));
    console.log(`weg: ${file}`);
  }
}
const todo = [...wanted].filter(([name]) => !fs.existsSync(path.join(OUT, `${name}.mp3`)));
console.log(`${wanted.size} zinnen, ${todo.length} nieuw in te spreken`);
if (!todo.length) process.exit(0);

const work = fs.mkdtempSync(path.join(ROOT, ".stem-"));
fs.writeFileSync(path.join(work, "todo.json"), JSON.stringify(todo));
fs.copyFileSync(path.join(ROOT, "scripts", "stem_piper.py"), path.join(work, "stem_piper.py"));
const mount = p => (process.platform === "win32" ? p.replace(/\\/g, "/") : p);
try {
  execFileSync(
    "docker",
    [
      "run", "--rm",
      "-v", `${mount(work)}:/work`,
      "-v", `${mount(OUT)}:/out`,
      "-v", "kozapp-stem-cache:/cache",
      "-e", "PIP_CACHE_DIR=/cache/pip",
      "python:3.13-slim",
      "bash", "-c",
      "pip install -q --disable-pip-version-check --root-user-action ignore 'piper-tts>=1.3' lameenc && python -I /work/stem_piper.py",
    ],
    { stdio: "inherit", env: { ...process.env, MSYS_NO_PATHCONV: "1" } },
  );
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}
