"use client";

import { useState, useTransition } from "react";
import { FileText, Pencil, Plus, Trash2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { QuoteDialog, type QuoteDTO } from "@/components/suppliers/QuoteDialog";
import {
  QUOTE_STATUSES,
  isQuoteStatus,
  quoteStatusMeta,
} from "@/lib/tasks/constants";
import { formatDateShort, formatEuro } from "@/lib/format";
import {
  deleteQuoteAction,
  setQuoteStatusAction,
} from "@/app/(app)/festivals/[festivalId]/leveranciers/actions";

export interface QuoteListItem extends QuoteDTO {
  year: number;
  supplierName: string;
}

function QuoteStatusSelect({ quote }: { quote: QuoteListItem }) {
  const [isPending, startTransition] = useTransition();
  const status = isQuoteStatus(quote.status) ? quote.status : "received";
  return (
    <select
      value={status}
      disabled={isPending}
      aria-label="Status offerte"
      onChange={(e) => startTransition(() => setQuoteStatusAction(quote.id, e.target.value))}
      className={cn(
        "h-6 cursor-pointer rounded-full border px-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-60",
        quoteStatusMeta[status].badgeClass
      )}
    >
      {QUOTE_STATUSES.map((s) => (
        <option key={s} value={s}>
          {quoteStatusMeta[s].label}
        </option>
      ))}
    </select>
  );
}

// Quotes with edit/delete, used on the supplier page (fixed supplier) and
// the edition cost overview (supplier shown per row).
export function QuoteList({
  quotes,
  years,
  supplierId,
  supplierOptions,
  defaultYearId,
  showSupplier,
  addLabel = "Offerte toevoegen",
}: {
  quotes: QuoteListItem[];
  years: { id: string; year: number }[];
  supplierId?: string;
  supplierOptions?: { id: string; name: string }[];
  defaultYearId?: string;
  showSupplier?: boolean;
  addLabel?: string;
}) {
  const [editing, setEditing] = useState<QuoteListItem | null>(null);
  const [open, setOpen] = useState(false);
  const [isPending, startTransition] = useTransition();

  function openDialog(quote: QuoteListItem | null) {
    setEditing(quote);
    setOpen(true);
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex justify-end">
        <Button type="button" size="sm" onClick={() => openDialog(null)}>
          <Plus />
          {addLabel}
        </Button>
      </div>

      {quotes.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/60 px-4 py-6 text-center text-sm text-muted-foreground">
          Nog geen offertes.
        </p>
      ) : (
        <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
          {quotes.map((quote) => (
            <div key={quote.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
              <div className="min-w-0 flex-1 basis-60">
                <p className="truncate text-sm font-medium">
                  {showSupplier && <span className="text-muted-foreground">{quote.supplierName} · </span>}
                  {quote.description}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {quote.year}
                  {quote.quoteDate && ` · offerte van ${formatDateShort(quote.quoteDate)}`}
                  {quote.validUntil && ` · geldig tot ${formatDateShort(quote.validUntil)}`}
                </p>
                {quote.notes && (
                  <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{quote.notes}</p>
                )}
              </div>
              <div className="text-right">
                <p className="text-sm font-semibold tabular-nums">{formatEuro(quote.amountCents)}</p>
                <p className="text-xs text-muted-foreground tabular-nums">
                  {formatEuro(Math.round(quote.amountCents * (1 + quote.vatRate / 100)))} incl. btw
                </p>
                {quote.invoicedCents != null && (
                  <p className="text-xs text-muted-foreground tabular-nums">
                    gefactureerd {formatEuro(quote.invoicedCents)}
                  </p>
                )}
              </div>
              <QuoteStatusSelect quote={quote} />
              <div className="flex items-center gap-0.5">
                {quote.fileId && (
                  <a
                    href={`/api/files/${quote.fileId}`}
                    target="_blank"
                    rel="noreferrer"
                    title={quote.fileName ?? "Offerte openen"}
                    className="inline-flex size-7 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <FileText className="size-4" />
                  </a>
                )}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  title="Bewerken"
                  onClick={() => openDialog(quote)}
                >
                  <Pencil />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  title="Verwijderen"
                  disabled={isPending}
                  onClick={() => {
                    if (window.confirm("Deze offerte verwijderen?")) {
                      startTransition(() => deleteQuoteAction(quote.id));
                    }
                  }}
                >
                  <Trash2 className="text-destructive" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <QuoteDialog
        quote={editing}
        supplierId={supplierId}
        supplierOptions={supplierOptions}
        years={years}
        defaultYearId={defaultYearId}
        open={open}
        onOpenChange={setOpen}
      />
    </div>
  );
}
