"use client";

import { useActionState } from "react";
import {
  createFestivalAction,
  type CreateFestivalState,
} from "@/app/(app)/dashboard/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

interface Municipality {
  id: string;
  name: string;
}

export function NewFestivalForm({ municipalities }: { municipalities: Municipality[] }) {
  const currentYear = new Date().getFullYear();
  const [state, formAction, isPending] = useActionState<
    CreateFestivalState,
    FormData
  >(createFestivalAction, null);

  return (
    <form action={formAction} className="flex flex-wrap items-end gap-3">
      {state?.error && (
        <p className="w-full rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {state.error}
        </p>
      )}
      <div className="flex flex-1 min-w-48 flex-col gap-1.5">
        <Label htmlFor="name">Naam festival</Label>
        <Input id="name" name="name" type="text" required placeholder="Bijv. Deurne Zomerfestival" />
      </div>
      <div className="flex w-40 flex-col gap-1.5">
        <Label htmlFor="municipalityId">Gemeente</Label>
        <Select name="municipalityId" defaultValue={municipalities[0]?.id}>
          <SelectTrigger id="municipalityId" className="w-full">
            <SelectValue placeholder="Kies een gemeente">
              {(value: string | null) =>
                municipalities.find((m) => m.id === value)?.name ?? "Kies een gemeente"
              }
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {municipalities.map((m) => (
              <SelectItem key={m.id} value={m.id}>
                {m.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex w-28 flex-col gap-1.5">
        <Label htmlFor="year">Jaar</Label>
        <Input id="year" name="year" type="number" defaultValue={currentYear} required />
      </div>
      <Button type="submit" disabled={isPending}>
        {isPending ? "..." : "Aanmaken"}
      </Button>
    </form>
  );
}
