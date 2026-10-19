"use client";

import { useState, useTransition } from "react";
import { Loader2, Trash2 } from "lucide-react";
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
import { ACT_STATUSES, actStatusMeta } from "@/lib/programme/constants";
import type { ActDTO, StageDTO } from "@/lib/programme/dto";
import { centsToInput, formatDayMonth } from "@/lib/format";
import {
  deleteActAction,
  saveActAction,
} from "@/app/(app)/festivals/[festivalId]/[year]/programma/actions";

interface Props {
  festivalYearId: string;
  act: ActDTO | null;
  stages: StageDTO[];
  eventDays: string[];
  defaultDate?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ActDialog(props: Props) {
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <ActForm {...props} />
      </DialogContent>
    </Dialog>
  );
}

function ActForm({ festivalYearId, act, stages, eventDays, defaultDate, onOpenChange }: Props) {
  const [form, setForm] = useState({
    name: act?.name ?? "",
    stageId: act?.stageId ?? stages[0]?.id ?? "",
    date: act?.date ?? defaultDate ?? "",
    startTime: act?.startTime ?? "",
    endTime: act?.endTime ?? "",
    status: act?.status ?? "idea",
    fee: act?.feeCents != null ? centsToInput(act.feeCents) : "",
    contactName: act?.contactName ?? "",
    email: act?.email ?? "",
    phone: act?.phone ?? "",
    notes: act?.notes ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const set = (key: keyof typeof form) => (value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  function save() {
    if (!form.name.trim()) {
      setError("Geef de act een naam.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await saveActAction(festivalYearId, act?.id ?? null, {
        ...form,
        stageId: form.stageId || null,
        date: form.date || null,
      });
      if ("error" in result) setError(result.error);
      else onOpenChange(false);
    });
  }

  function remove() {
    if (!act || !window.confirm(`“${act.name}” verwijderen uit het programma?`)) return;
    startTransition(async () => {
      await deleteActAction(act.id);
      onOpenChange(false);
    });
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{act ? "Act bewerken" : "Act toevoegen"}</DialogTitle>
        <DialogDescription>
          Tijden na middernacht horen bij dezelfde festivaldag (bijv. 23:00 – 00:30).
        </DialogDescription>
      </DialogHeader>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="a-name">Artiest / act</Label>
          <Input id="a-name" value={form.name} autoFocus onChange={(e) => set("name")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-stage">Podium</Label>
          <NativeSelect id="a-stage" value={form.stageId} onChange={(e) => set("stageId")(e.target.value)}>
            <option value="">Nog geen podium</option>
            {stages.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-status">Status</Label>
          <NativeSelect id="a-status" value={form.status} onChange={(e) => set("status")(e.target.value)}>
            {ACT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {actStatusMeta[s].label}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="a-date">Dag</Label>
          <Input id="a-date" type="date" value={form.date} onChange={(e) => set("date")(e.target.value)} />
          {eventDays.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {eventDays.map((day) => (
                <Button
                  key={day}
                  type="button"
                  size="xs"
                  variant={form.date === day ? "default" : "outline"}
                  onClick={() => set("date")(day)}
                >
                  {formatDayMonth(`${day}T00:00:00.000Z`)}
                </Button>
              ))}
            </div>
          )}
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-start">Van</Label>
          <Input id="a-start" type="time" value={form.startTime} onChange={(e) => set("startTime")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-end">Tot</Label>
          <Input id="a-end" type="time" value={form.endTime} onChange={(e) => set("endTime")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="a-fee">Gage excl. btw (€)</Label>
          <Input
            id="a-fee"
            inputMode="decimal"
            value={form.fee}
            onChange={(e) => set("fee")(e.target.value)}
            placeholder="Optioneel"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-contact">Contactpersoon / boeker</Label>
          <Input id="a-contact" value={form.contactName} onChange={(e) => set("contactName")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="a-phone">Telefoon</Label>
          <Input id="a-phone" value={form.phone} onChange={(e) => set("phone")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="a-email">E-mail</Label>
          <Input id="a-email" value={form.email} onChange={(e) => set("email")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="a-notes">Notities (rider, techniek, afspraken)</Label>
          <Textarea id="a-notes" value={form.notes} onChange={(e) => set("notes")(e.target.value)} />
        </div>
      </div>

      {error && <p className="text-sm text-destructive">{error}</p>}

      <DialogFooter className="sm:justify-between">
        {act ? (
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
          <Button type="button" disabled={isPending} onClick={save}>
            {isPending && <Loader2 className="animate-spin" />}
            Opslaan
          </Button>
        </div>
      </DialogFooter>
    </>
  );
}
