"use client";

import { useTransition } from "react";
import { useRouter } from "next/navigation";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { deleteSupplierAction } from "@/app/(app)/festivals/[festivalId]/leveranciers/actions";

export function DeleteSupplierButton({
  festivalId,
  supplierId,
}: {
  festivalId: string;
  supplierId: string;
}) {
  const router = useRouter();
  const [isPending, startTransition] = useTransition();
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      title="Leverancier verwijderen"
      disabled={isPending}
      className="text-destructive"
      onClick={() => {
        if (!window.confirm("Deze leverancier en al zijn offertes verwijderen?")) return;
        startTransition(async () => {
          await deleteSupplierAction(supplierId);
          router.push(`/festivals/${festivalId}/leveranciers`);
        });
      }}
    >
      <Trash2 />
    </Button>
  );
}
