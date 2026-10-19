"use client";

import { useState, useTransition } from "react";
import { Copy, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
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
import { Progress } from "@/components/ui/progress";
import { Textarea } from "@/components/ui/textarea";
import { centsToInput, euroToCents, formatDateShort, formatEuro } from "@/lib/format";
import {
  copyTicketPhasesAction,
  createTicketPhaseAction,
  deleteTicketPhaseAction,
  setTicketsSoldAction,
  updateTicketPhaseAction,
} from "@/app/(app)/festivals/[festivalId]/[year]/tickets/actions";

export interface TicketPhaseDTO {
  id: string;
  name: string;
  priceCents: number;
  quantity: number | null;
  sold: number;
  salesStart: string | null; // yyyy-mm-dd
  salesEnd: string | null;
  notes: string;
}

export function TicketPhases({
  festivalYearId,
  phases,
  copyFrom,
}: {
  festivalYearId: string;
  phases: TicketPhaseDTO[];
  copyFrom: { id: string; year: number } | null;
}) {
  const [editing, setEditing] = useState<TicketPhaseDTO | null>(null);
  const [open, setOpen] = useState(false);
  const [openCount, setOpenCount] = useState(0);
  const [isPending, startTransition] = useTransition();

  function openDialog(phase: TicketPhaseDTO | null) {
    setEditing(phase);
    setOpenCount((count) => count + 1);
    setOpen(true);
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {phases.length === 0 && copyFrom && (
          <Button
            type="button"
            variant="outline"
            disabled={isPending}
            onClick={() => startTransition(() => copyTicketPhasesAction(festivalYearId, copyFrom.id))}
          >
            {isPending ? <Loader2 className="animate-spin" /> : <Copy />}
            Overnemen van {copyFrom.year}
          </Button>
        )}
        <Button type="button" onClick={() => openDialog(null)}>
          <Plus />
          Ticketfase toevoegen
        </Button>
      </div>

      {phases.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/60 px-4 py-8 text-center text-sm text-muted-foreground">
          Nog geen ticketfases. Voeg bijvoorbeeld “Early bird”, “Regulier” en “Deurverkoop” toe.
        </p>
      ) : (
        <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
          {phases.map((phase) => (
            <PhaseRow
              key={`${phase.id}-${phase.sold}`}
              phase={phase}
              onEdit={() => openDialog(phase)}
            />
          ))}
        </div>
      )}

      <PhaseDialog
        key={openCount}
        festivalYearId={festivalYearId}
        phase={editing}
        open={open}
        onOpenChange={setOpen}
      />
    </div>
  );
}

function PhaseRow({ phase, onEdit }: { phase: TicketPhaseDTO; onEdit: () => void }) {
  const [sold, setSold] = useState(String(phase.sold));
  const [isPending, startTransition] = useTransition();
  const percent = phase.quantity ? Math.min(100, (phase.sold / phase.quantity) * 100) : 0;

  function commitSold() {
    const value = Number.parseInt(sold, 10);
    if (!Number.isFinite(value) || value < 0 || value === phase.sold) {
      setSold(String(phase.sold));
      return;
    }
    startTransition(() => setTicketsSoldAction(phase.id, value));
  }

  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-3 px-4 py-4">
      <div className="min-w-0 flex-1 basis-52">
        <p className="font-medium">{phase.name}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {phase.salesStart || phase.salesEnd
            ? `${phase.salesStart ? formatDateShort(phase.salesStart) : "…"} t/m ${
                phase.salesEnd ? formatDateShort(phase.salesEnd) : "…"
              }`
            : "Geen verkoopperiode ingesteld"}
        </p>
        {phase.notes && <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{phase.notes}</p>}
      </div>
      <div className="w-24 text-right">
        <p className="text-lg font-semibold tabular-nums">{formatEuro(phase.priceCents)}</p>
        <p className="text-xs text-muted-foreground">per ticket</p>
      </div>
      <div className="flex w-44 flex-col gap-1.5">
        <div className="flex items-center gap-1.5 text-sm">
          <Input
            value={sold}
            disabled={isPending}
            inputMode="numeric"
            aria-label={`Verkocht — ${phase.name}`}
            onChange={(e) => setSold(e.target.value.replace(/\D/g, ""))}
            onBlur={commitSold}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
            }}
            className="h-7 w-16 text-right tabular-nums"
          />
          <span className="text-muted-foreground">
            / {phase.quantity ?? "∞"} verkocht
          </span>
        </div>
        {phase.quantity ? <Progress value={percent} className="h-1.5" /> : <div className="h-1.5" />}
      </div>
      <div className="w-24 text-right">
        <p className="text-sm font-semibold tabular-nums">{formatEuro(phase.sold * phase.priceCents)}</p>
        <p className="text-xs text-muted-foreground">omzet</p>
      </div>
      <Button type="button" variant="ghost" size="icon-sm" title="Bewerken" onClick={onEdit}>
        <Pencil />
      </Button>
    </div>
  );
}

function PhaseDialog({
  festivalYearId,
  phase,
  open,
  onOpenChange,
}: {
  festivalYearId: string;
  phase: TicketPhaseDTO | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [form, setForm] = useState({
    name: phase?.name ?? "",
    price: phase ? centsToInput(phase.priceCents) : "",
    quantity: phase?.quantity != null ? String(phase.quantity) : "",
    sold: String(phase?.sold ?? 0),
    salesStart: phase?.salesStart ?? "",
    salesEnd: phase?.salesEnd ?? "",
    notes: phase?.notes ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const set = (key: keyof typeof form) => (value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  function submit() {
    if (!form.name.trim()) {
      setError("Geef de fase een naam.");
      return;
    }
    setError(null);
    const input = {
      name: form.name,
      priceCents: euroToCents(form.price),
      quantity: form.quantity ? Number.parseInt(form.quantity, 10) : null,
      sold: Number.parseInt(form.sold, 10) || 0,
      salesStart: form.salesStart || null,
      salesEnd: form.salesEnd || null,
      notes: form.notes,
    };
    startTransition(async () => {
      if (phase) await updateTicketPhaseAction(phase.id, input);
      else await createTicketPhaseAction(festivalYearId, input);
      onOpenChange(false);
    });
  }

  function remove() {
    if (!phase || !window.confirm(`Ticketfase “${phase.name}” verwijderen?`)) return;
    startTransition(async () => {
      await deleteTicketPhaseAction(phase.id);
      onOpenChange(false);
    });
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{phase ? "Ticketfase bewerken" : "Nieuwe ticketfase"}</DialogTitle>
          <DialogDescription>Prijs per ticket, beschikbaar aantal en verkoopperiode.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label htmlFor="t-name">Naam</Label>
            <Input
              id="t-name"
              value={form.name}
              autoFocus
              onChange={(e) => set("name")(e.target.value)}
              placeholder="Bijv. Early bird"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="t-price">Prijs per ticket (€)</Label>
            <Input
              id="t-price"
              inputMode="decimal"
              value={form.price}
              onChange={(e) => set("price")(e.target.value)}
              placeholder="0,00"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="t-quantity">Beschikbaar aantal</Label>
            <Input
              id="t-quantity"
              inputMode="numeric"
              value={form.quantity}
              onChange={(e) => set("quantity")(e.target.value.replace(/\D/g, ""))}
              placeholder="Onbeperkt"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="t-start">Start verkoop</Label>
            <Input id="t-start" type="date" value={form.salesStart} onChange={(e) => set("salesStart")(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="t-end">Einde verkoop</Label>
            <Input id="t-end" type="date" value={form.salesEnd} onChange={(e) => set("salesEnd")(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="t-sold">Verkocht</Label>
            <Input
              id="t-sold"
              inputMode="numeric"
              value={form.sold}
              onChange={(e) => set("sold")(e.target.value.replace(/\D/g, ""))}
            />
          </div>
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label htmlFor="t-notes">Notities</Label>
            <Textarea id="t-notes" value={form.notes} onChange={(e) => set("notes")(e.target.value)} className="min-h-14" />
          </div>
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <DialogFooter className="sm:justify-between">
          {phase ? (
            <Button type="button" variant="destructive" disabled={isPending} onClick={remove}>
              <Trash2 />
              Verwijderen
            </Button>
          ) : (
            <span />
          )}
          <div className="flex gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Annuleren
            </Button>
            <Button type="button" disabled={isPending} onClick={submit}>
              {isPending && <Loader2 className="animate-spin" />}
              Opslaan
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
