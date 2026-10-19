import type { FileAsset, FestivalYear, Quote, Supplier } from "@prisma/client";
import type { QuoteListItem } from "@/components/suppliers/QuoteList";
import type { SupplierDTO } from "@/components/suppliers/SupplierDialog";
import { toDateInput } from "@/lib/format";

type QuoteRow = Quote & {
  festivalYear: Pick<FestivalYear, "year">;
  supplier: Pick<Supplier, "name">;
  file: Pick<FileAsset, "filename"> | null;
};

export function toQuoteItem(quote: QuoteRow): QuoteListItem {
  return {
    id: quote.id,
    supplierId: quote.supplierId,
    supplierName: quote.supplier.name,
    festivalYearId: quote.festivalYearId,
    year: quote.festivalYear.year,
    description: quote.description,
    amountCents: quote.amountCents,
    vatRate: quote.vatRate,
    invoicedCents: quote.invoicedCents,
    status: quote.status,
    quoteDate: quote.quoteDate ? toDateInput(quote.quoteDate) : null,
    validUntil: quote.validUntil ? toDateInput(quote.validUntil) : null,
    notes: quote.notes,
    fileId: quote.fileId,
    fileName: quote.file?.filename ?? null,
  };
}

export function toSupplierDTO(supplier: Supplier): SupplierDTO {
  return {
    id: supplier.id,
    name: supplier.name,
    category: supplier.category,
    contactName: supplier.contactName,
    email: supplier.email,
    phone: supplier.phone,
    website: supplier.website,
    notes: supplier.notes,
  };
}

// What a quote effectively costs: the final invoice if known, else the
// quoted amount. Rejected quotes cost nothing.
export function effectiveCents(quote: {
  status: string;
  amountCents: number;
  invoicedCents: number | null;
}): number {
  if (quote.status === "rejected") return 0;
  return quote.invoicedCents ?? quote.amountCents;
}

export function percentChange(previous: number, current: number): number | null {
  if (previous <= 0) return null;
  return Math.round(((current - previous) / previous) * 100);
}
