"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { createMeetingAction } from "@/app/(app)/festivals/[festivalId]/vergaderingen/actions";

function defaultDateTime(): string {
  // Next full hour, as a floating local value for <input type="datetime-local">.
  const now = new Date();
  now.setMinutes(0, 0, 0);
  now.setHours(now.getHours() + 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:00`;
}

export function NewMeetingButton({
  festivalId,
  years,
  defaultYearId,
}: {
  festivalId: string;
  years: { id: string; year: number }[];
  defaultYearId?: string;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [date, setDate] = useState("");
  const [location, setLocation] = useState("");
  const [yearId, setYearId] = useState(defaultYearId ?? "");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function submit() {
    if (!title.trim() || !date) {
      setError("Vul een titel en een datum in.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const { id } = await createMeetingAction(festivalId, {
        title,
        date,
        location,
        festivalYearId: yearId || null,
      });
      setOpen(false);
      router.push(`/festivals/${festivalId}/vergaderingen/${id}`);
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) {
          setTitle("");
          setLocation("");
          setDate(defaultDateTime());
          setError(null);
        }
      }}
    >
      <DialogTrigger render={<Button type="button" />}>
        <Plus />
        Nieuwe vergadering
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Nieuwe vergadering</DialogTitle>
          <DialogDescription>
            Je kunt notulen, besluiten en taken ook later invullen.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="meeting-title">Titel</Label>
            <Input
              id="meeting-title"
              value={title}
              autoFocus
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Bijv. Bestuursvergadering oktober"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="meeting-date">Datum en tijd</Label>
            <Input
              id="meeting-date"
              type="datetime-local"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="meeting-location">Locatie</Label>
            <Input
              id="meeting-location"
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              placeholder="Optioneel"
            />
          </div>
          {years.length > 0 && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="meeting-year">Editie</Label>
              <NativeSelect
                id="meeting-year"
                value={yearId}
                onChange={(e) => setYearId(e.target.value)}
              >
                <option value="">Algemeen (geen specifieke editie)</option>
                {years.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.year}
                  </option>
                ))}
              </NativeSelect>
            </div>
          )}
          {error && <p className="text-sm text-destructive">{error}</p>}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => setOpen(false)}>
            Annuleren
          </Button>
          <Button type="button" disabled={isPending} onClick={submit}>
            {isPending && <Loader2 className="animate-spin" />}
            Aanmaken
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
