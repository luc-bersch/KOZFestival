"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { putFile } from "@/lib/storage";
import { parseDateInput } from "@/lib/format";
import { isQuoteStatus, SUPPLIER_CATEGORIES } from "@/lib/tasks/constants";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

const supplierSchema = z.object({
  name: z.string().trim().min(1).max(200),
  category: z.string().refine((v) => SUPPLIER_CATEGORIES.some((c) => c.value === v)),
  contactName: z.string().trim().max(200).optional().default(""),
  email: z.string().trim().max(200).optional().default(""),
  phone: z.string().trim().max(100).optional().default(""),
  website: z.string().trim().max(300).optional().default(""),
  notes: z.string().max(20_000).optional().default(""),
});

export type SupplierInput = z.input<typeof supplierSchema>;

async function loadSupplier(supplierId: string) {
  const supplier = await prisma.supplier.findUnique({ where: { id: supplierId } });
  if (!supplier) throw new Error("Not found");
  await assertFestivalAccess(supplier.festivalId);
  return supplier;
}

export async function createSupplierAction(festivalId: string, input: SupplierInput) {
  await assertFestivalAccess(festivalId);
  const data = supplierSchema.parse(input);
  const supplier = await prisma.supplier.create({ data: { festivalId, ...data } });
  refresh(festivalId);
  return { id: supplier.id };
}

export async function updateSupplierAction(supplierId: string, input: SupplierInput) {
  const supplier = await loadSupplier(supplierId);
  const data = supplierSchema.parse(input);
  await prisma.supplier.update({ where: { id: supplierId }, data });
  refresh(supplier.festivalId);
}

export async function deleteSupplierAction(supplierId: string) {
  const supplier = await loadSupplier(supplierId);
  await prisma.supplier.delete({ where: { id: supplierId } });
  refresh(supplier.festivalId);
}

// --- Quotes ---------------------------------------------------------------

function quoteFieldsFromForm(formData: FormData) {
  const amount = String(formData.get("amount") ?? "");
  const invoiced = String(formData.get("invoiced") ?? "").trim();
  const parseCents = (value: string) => {
    const normalized = value
      .replace(/[^0-9,.-]/g, "")
      .replace(/\.(?=\d{3}(\D|$))/g, "")
      .replace(",", ".");
    const parsed = Number.parseFloat(normalized);
    return Number.isFinite(parsed) ? Math.round(parsed * 100) : null;
  };
  const status = String(formData.get("status") ?? "received");
  return {
    description: String(formData.get("description") ?? "").trim().slice(0, 500),
    amountCents: parseCents(amount) ?? 0,
    invoicedCents: invoiced ? parseCents(invoiced) : null,
    vatRate: Math.min(100, Math.max(0, Number.parseInt(String(formData.get("vatRate") ?? "21"), 10) || 0)),
    status: isQuoteStatus(status) ? status : "received",
    quoteDate: parseDateInput(formData.get("quoteDate")),
    validUntil: parseDateInput(formData.get("validUntil")),
    notes: String(formData.get("notes") ?? "").slice(0, 20_000),
    festivalYearId: String(formData.get("festivalYearId") ?? ""),
  };
}

async function storeQuoteFile(formData: FormData, userId: string, festivalId: string) {
  const file = formData.get("file");
  if (!(file instanceof File) || file.size === 0) return null;
  if (file.size > 15 * 1024 * 1024) throw new Error("Bestand is te groot (max 15 MB)");
  const buffer = Buffer.from(await file.arrayBuffer());
  const storageKey = await putFile(buffer);
  const asset = await prisma.fileAsset.create({
    data: {
      ownerId: userId,
      festivalId,
      kind: "quote",
      storageKey,
      mimeType: file.type || "application/octet-stream",
      filename: file.name,
      size: buffer.byteLength,
    },
  });
  return asset.id;
}

export type QuoteFormState = { error: string } | { ok: true } | null;

export async function saveQuoteAction(
  quoteId: string | null,
  _prev: QuoteFormState,
  formData: FormData
): Promise<QuoteFormState> {
  const supplierId = String(formData.get("supplierId") ?? "");
  if (!supplierId) return { error: "Kies een leverancier." };
  const supplier = await loadSupplier(supplierId);
  const { userId } = await assertFestivalAccess(supplier.festivalId);
  const fields = quoteFieldsFromForm(formData);

  if (!fields.description) return { error: "Geef de offerte een omschrijving." };
  const year = await prisma.festivalYear.findFirst({
    where: { id: fields.festivalYearId, festivalId: supplier.festivalId },
  });
  if (!year) return { error: "Kies een editie." };

  const fileId = await storeQuoteFile(formData, userId, supplier.festivalId);
  const data = {
    description: fields.description,
    amountCents: fields.amountCents,
    invoicedCents: fields.invoicedCents,
    vatRate: fields.vatRate,
    status: fields.status,
    quoteDate: fields.quoteDate,
    validUntil: fields.validUntil,
    notes: fields.notes,
    festivalYearId: year.id,
    ...(fileId ? { fileId } : {}),
  };

  if (quoteId) {
    const existing = await prisma.quote.findFirst({ where: { id: quoteId, supplierId } });
    if (!existing) return { error: "Offerte niet gevonden." };
    await prisma.quote.update({ where: { id: quoteId }, data });
  } else {
    await prisma.quote.create({ data: { supplierId, ...data } });
  }

  refresh(supplier.festivalId);
  return { ok: true };
}

export async function setQuoteStatusAction(quoteId: string, status: string) {
  const quote = await prisma.quote.findUnique({ where: { id: quoteId }, include: { supplier: true } });
  if (!quote) throw new Error("Not found");
  await assertFestivalAccess(quote.supplier.festivalId);
  if (!isQuoteStatus(status)) throw new Error("Invalid status");
  await prisma.quote.update({ where: { id: quoteId }, data: { status } });
  refresh(quote.supplier.festivalId);
}

export async function deleteQuoteAction(quoteId: string) {
  const quote = await prisma.quote.findUnique({ where: { id: quoteId }, include: { supplier: true } });
  if (!quote) throw new Error("Not found");
  await assertFestivalAccess(quote.supplier.festivalId);
  await prisma.quote.delete({ where: { id: quoteId } });
  refresh(quote.supplier.festivalId);
}
