"use client";

import { useActionState } from "react";
import { addFestivalYearAction, type AddYearState } from "@/app/(app)/festivals/[festivalId]/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export function AddFestivalYearForm({ festivalId }: { festivalId: string }) {
  const currentYear = new Date().getFullYear();
  const [state, formAction, isPending] = useActionState<AddYearState, FormData>(
    addFestivalYearAction,
    null
  );

  return (
    <form action={formAction} className="flex items-end gap-3">
      <input type="hidden" name="festivalId" value={festivalId} />
      {state?.error && (
        <p className="w-full rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {state.error}
        </p>
      )}
      <div className="flex w-28 flex-col gap-1.5">
        <Label htmlFor="year">Jaar</Label>
        <Input id="year" name="year" type="number" defaultValue={currentYear + 1} required />
      </div>
      <Button type="submit" variant="outline" disabled={isPending}>
        {isPending ? "..." : "Toevoegen"}
      </Button>
    </form>
  );
}
