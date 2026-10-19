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
import { RUN_KINDS } from "@/lib/programme/constants";
import type { RunItemDTO } from "@/lib/programme/dto";
import type { MemberDTO } from "@/lib/tasks/dto";
import {
  deleteRunItemAction,
  saveRunItemAction,
} from "@/app/(app)/festivals/[festivalId]/[year]/draaiboek/actions";

interface Props {
  festivalYearId: string;
  item: RunItemDTO | null;
  members: MemberDTO[];
  defaultDate?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function RunItemDialog(props: Props) {
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <RunItemForm {...props} />
      </DialogContent>
    </Dialog>
  );
}

function RunItemForm({ festivalYearId, item, members, defaultDate, onOpenChange }: Props) {
  const [form, setForm] = useState({
    date: item?.date ?? defaultDate ?? "",
    time: item?.time ?? "",
    endTime: item?.endTime ?? "",
    title: item?.title ?? "",
    kind: item?.kind ?? "logistics",
    responsibleId: item?.responsibleId ?? "",
    description: item?.description ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const set = (key: keyof typeof form) => (value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  function save() {
    if (!form.title.trim() || !form.date) {
      setError("Vul een titel en een datum in.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await saveRunItemAction(festivalYearId, item?.id ?? null, {
        ...form,
        responsibleId: form.responsibleId || null,
      });
      if ("error" in result) setError(result.error);
      else onOpenChange(false);
    });
  }

  function remove() {
    if (!item || !window.confirm(`“${item.title}” uit het draaiboek verwijderen?`)) return;
    startTransition(async () => {
      await deleteRunItemAction(item.id);
      onOpenChange(false);
    });
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{item ? "Onderdeel bewerken" : "Onderdeel toevoegen"}</DialogTitle>
        <DialogDescription>
          Een regel in het draaiboek: wat gebeurt er wanneer, en wie is verantwoordelijk?
        </DialogDescription>
      </DialogHeader>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="r-title">Wat</Label>
          <Input
            id="r-title"
            value={form.title}
            autoFocus
            onChange={(e) => set("title")(e.target.value)}
            placeholder="Bijv. Terrein open voor publiek"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="r-date">Dag</Label>
          <Input id="r-date" type="date" value={form.date} onChange={(e) => set("date")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="r-kind">Soort</Label>
          <NativeSelect id="r-kind" value={form.kind} onChange={(e) => set("kind")(e.target.value)}>
            {RUN_KINDS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="r-time">Van</Label>
          <Input id="r-time" type="time" value={form.time} onChange={(e) => set("time")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="r-end">Tot</Label>
          <Input id="r-end" type="time" value={form.endTime} onChange={(e) => set("endTime")(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="r-who">Verantwoordelijke</Label>
          <NativeSelect
            id="r-who"
            value={form.responsibleId}
            onChange={(e) => set("responsibleId")(e.target.value)}
          >
            <option value="">Niemand</option>
            {members.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="r-desc">Toelichting</Label>
          <Textarea
            id="r-desc"
            value={form.description}
            onChange={(e) => set("description")(e.target.value)}
            placeholder="Details, afspraken, telefoonnummers…"
          />
        </div>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <DialogFooter className="sm:justify-between">
        {item ? (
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
