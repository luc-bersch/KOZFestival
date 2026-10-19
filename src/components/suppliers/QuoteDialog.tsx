"use client";

import { useActionState, useEffect, useState } from "react";
import { Loader2, Paperclip } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { QUOTE_STATUSES, quoteStatusMeta } from "@/lib/tasks/constants";
import { centsToInput, toDateInput } from "@/lib/format";
import {
  saveQuoteAction,
  type QuoteFormState,
} from "@/app/(app)/festivals/[festivalId]/leveranciers/actions";

export interface QuoteDTO {
  id: string;
  supplierId: string;
  festivalYearId: string;
  description: string;
  amountCents: number;
  vatRate: number;
  invoicedCents: number | null;
  status: string;
  quoteDate: string | null;
  validUntil: string | null;
  notes: string;
  fileId: string | null;
  fileName: string | null;
}

interface Props {
  quote: QuoteDTO | null;
  // Fixed supplier (supplier page) or a list to choose from (cost overview).
  supplierId?: string;
  supplierOptions?: { id: string; name: string }[];
  years: { id: string; year: number }[];
  defaultYearId?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function QuoteDialog(props: Props) {
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <QuoteForm key={props.quote?.id ?? "new"} {...props} />
      </DialogContent>
    </Dialog>
  );
}

function QuoteForm({
  quote,
  supplierId,
  supplierOptions,
  years,
  defaultYearId,
  onOpenChange,
}: Props) {
  const [state, formAction, isPending] = useActionState<QuoteFormState, FormData>(
    saveQuoteAction.bind(null, quote?.id ?? null),
    null
  );
  const [fileName, setFileName] = useState<string | null>(null);

  useEffect(() => {
    if (state && "ok" in state) onOpenChange(false);
  }, [state, onOpenChange]);

  return (
    <form action={formAction} className="flex flex-col gap-4">
      <DialogHeader>
        <DialogTitle>{quote ? "Offerte bewerken" : "Nieuwe offerte"}</DialogTitle>
        <DialogDescription>
          Bedragen exclusief btw. Zo kun je prijzen van verschillende jaren eerlijk vergelijken.
        </DialogDescription>
      </DialogHeader>

      {supplierOptions ? (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-supplier">Leverancier</Label>
          <NativeSelect id="q-supplier" name="supplierId" defaultValue={quote?.supplierId ?? ""} required>
            <option value="" disabled>
              Kies een leverancier
            </option>
            {supplierOptions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
        </div>
      ) : (
        <input type="hidden" name="supplierId" value={supplierId ?? quote?.supplierId ?? ""} />
      )}

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="q-description">Omschrijving</Label>
          <Input
            id="q-description"
            name="description"
            required
            autoFocus
            defaultValue={quote?.description ?? ""}
            placeholder="Bijv. Geluid hoofdpodium, 2 dagen"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-year">Editie</Label>
          <NativeSelect
            id="q-year"
            name="festivalYearId"
            defaultValue={quote?.festivalYearId ?? defaultYearId ?? years[0]?.id}
            required
          >
            {years.map((y) => (
              <option key={y.id} value={y.id}>
                {y.year}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-status">Status</Label>
          <NativeSelect id="q-status" name="status" defaultValue={quote?.status ?? "received"}>
            {QUOTE_STATUSES.map((s) => (
              <option key={s} value={s}>
                {quoteStatusMeta[s].label}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-amount">Bedrag excl. btw (€)</Label>
          <Input
            id="q-amount"
            name="amount"
            inputMode="decimal"
            defaultValue={quote ? centsToInput(quote.amountCents) : ""}
            placeholder="0,00"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-vat">Btw-percentage</Label>
          <NativeSelect id="q-vat" name="vatRate" defaultValue={String(quote?.vatRate ?? 21)}>
            <option value="21">21%</option>
            <option value="9">9%</option>
            <option value="0">0%</option>
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-date">Offertedatum</Label>
          <Input id="q-date" name="quoteDate" type="date" defaultValue={toDateInput(quote?.quoteDate)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="q-valid">Geldig tot</Label>
          <Input id="q-valid" name="validUntil" type="date" defaultValue={toDateInput(quote?.validUntil)} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="q-invoiced">Uiteindelijk gefactureerd excl. btw (€)</Label>
          <Input
            id="q-invoiced"
            name="invoiced"
            inputMode="decimal"
            defaultValue={quote?.invoicedCents != null ? centsToInput(quote.invoicedCents) : ""}
            placeholder="Optioneel — vul in na afloop"
          />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="q-notes">Notities</Label>
          <Textarea id="q-notes" name="notes" defaultValue={quote?.notes ?? ""} className="min-h-16" />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="q-file">Offerte (pdf of afbeelding)</Label>
          <label
            htmlFor="q-file"
            className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed border-input px-3 py-2 text-sm text-muted-foreground hover:bg-muted/50"
          >
            <Paperclip className="size-4" />
            {fileName ?? quote?.fileName ?? "Bestand kiezen…"}
          </label>
          <input
            id="q-file"
            name="file"
            type="file"
            accept=".pdf,image/*"
            className="sr-only"
            onChange={(e) => setFileName(e.target.files?.[0]?.name ?? null)}
          />
        </div>
      </div>

      {state && "error" in state && <p className="text-sm text-destructive">{state.error}</p>}

      <DialogFooter>
        <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
          Annuleren
        </Button>
        <Button type="submit" disabled={isPending}>
          {isPending && <Loader2 className="animate-spin" />}
          Opslaan
        </Button>
      </DialogFooter>
    </form>
  );
}
