// Storage abstraction: backed by the local filesystem. In production
// (Railway) STORAGE_DIR points at a persistent volume, e.g. /data/files.
// Swap this module for S3-compatible storage later — callers never
// construct URLs directly, downloads always go through /api/files/[fileId],
// so the backing store is invisible to the rest of the app.
import { randomUUID } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const STORAGE_ROOT = process.env.STORAGE_DIR
  ? path.resolve(process.env.STORAGE_DIR)
  : path.join(process.cwd(), ".local-storage");

export async function putFile(buffer: Buffer): Promise<string> {
  await mkdir(STORAGE_ROOT, { recursive: true });
  const storageKey = randomUUID();
  await writeFile(path.join(STORAGE_ROOT, storageKey), buffer);
  return storageKey;
}

export async function getFile(storageKey: string): Promise<Buffer> {
  return readFile(path.join(STORAGE_ROOT, storageKey));
}
