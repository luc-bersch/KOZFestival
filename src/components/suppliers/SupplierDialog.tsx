"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Pencil, Plus } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { SUPPLIER_CATEGORIES } from "@/lib/tasks/constants";
import {
  createSupplierAction,
  updateSupplierAction,
} from "@/app/(app)/festivals/[festivalId]/leveranciers/actions";

export interface SupplierDTO {
  id: string;
  name: string;
  category: string;
  contactName: string;
  email: string;
  phone: string;
  website: string;
  notes: string;
}

export function SupplierDialog({
  festivalId,
  supplier,
}: {
  festivalId: string;
  supplier?: SupplierDTO;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const initialForm = () => ({
    name: supplier?.name ?? "",
    category: supplier?.category ?? "other",
    contactName: supplier?.contactName ?? "",
    email: supplier?.email ?? "",
    phone: supplier?.phone ?? "",
    website: supplier?.website ?? "",
    notes: supplier?.notes ?? "",
  });
  const [form, setForm] = useState(initialForm);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  const set = (key: keyof typeof form) => (value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  function submit() {
    if (!form.name.trim()) {
      setError("Geef de leverancier een naam.");
      return;
    }
    setError(null);
    startTransition(async () => {
      if (supplier) {
        await updateSupplierAction(supplier.id, form);
        setOpen(false);
      } else {
        const { id } = await createSupplierAction(festivalId, form);
        setOpen(false);
        router.push(`/festivals/${festivalId}/leveranciers/${id}`);
      }
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) {
          setForm(initialForm());
          setError(null);
        }
        setOpen(next);
      }}
    >
      <DialogTrigger render={<Button type="button" variant={supplier ? "outline" : "default"} />}>
        {supplier ? <Pencil /> : <Plus />}
        {supplier ? "Bewerken" : "Nieuwe leverancier"}
      </DialogTrigger>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{supplier ? "Leverancier bewerken" : "Nieuwe leverancier"}</DialogTitle>
          <DialogDescription>
            Leveranciers gelden voor alle edities; offertes leg je per jaar vast.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label htmlFor="s-name">Naam</Label>
            <Input
              id="s-name"
              value={form.name}
              autoFocus
              onChange={(e) => set("name")(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label htmlFor="s-category">Soort</Label>
            <NativeSelect
              id="s-category"
              value={form.category}
              onChange={(e) => set("category")(e.target.value)}
            >
              {SUPPLIER_CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="s-contact">Contactpersoon</Label>
            <Input
              id="s-contact"
              value={form.contactName}
              onChange={(e) => set("contactName")(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="s-phone">Telefoon</Label>
            <Input id="s-phone" value={form.phone} onChange={(e) => set("phone")(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="s-email">E-mail</Label>
            <Input id="s-email" value={form.email} onChange={(e) => set("email")(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="s-website">Website</Label>
            <Input
              id="s-website"
              value={form.website}
              onChange={(e) => set("website")(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label htmlFor="s-notes">Notities</Label>
            <Textarea
              id="s-notes"
              value={form.notes}
              onChange={(e) => set("notes")(e.target.value)}
              placeholder="Bijv. ervaringen, afspraken, levertijden"
            />
          </div>
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => setOpen(false)}>
            Annuleren
          </Button>
          <Button type="button" disabled={isPending} onClick={submit}>
            {isPending && <Loader2 className="animate-spin" />}
            Opslaan
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
