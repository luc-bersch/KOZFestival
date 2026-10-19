import Link from "next/link";
import { Mail, Phone, Search, TrendingDown, TrendingUp } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { EmptyState } from "@/components/common/EmptyState";
import { SupplierDialog } from "@/components/suppliers/SupplierDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { SUPPLIER_CATEGORIES, supplierCategoryLabel } from "@/lib/tasks/constants";
import { effectiveCents, percentChange } from "@/lib/suppliers/dto";
import { fold } from "@/lib/search/text";
import { formatEuro } from "@/lib/format";

export default async function SuppliersPage({
  params,
  searchParams,
}: {
  params: Promise<{ festivalId: string }>;
  searchParams: Promise<{ q?: string; categorie?: string }>;
}) {
  const { festivalId } = await params;
  const { q = "", categorie = "" } = await searchParams;
  const { festival } = await requireFestivalPage(festivalId);

  const suppliers = await prisma.supplier.findMany({
    where: { festivalId, ...(categorie ? { category: categorie } : {}) },
    orderBy: { name: "asc" },
    include: { quotes: { include: { festivalYear: true } } },
  });

  const needle = fold(q.trim());
  const visible = needle
    ? suppliers.filter((s) =>
        fold(`${s.name} ${s.contactName} ${s.notes} ${supplierCategoryLabel(s.category)}`).includes(needle)
      )
    : suppliers;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Leveranciers"
        description="Je leveranciers en hun offertes, per jaar vastgelegd — zodat je volgend jaar weet wat het kostte."
        actions={<SupplierDialog festivalId={festivalId} />}
      />

      <form className="flex flex-wrap gap-2">
        <div className="relative min-w-52 flex-1 sm:max-w-sm">
          <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input name="q" defaultValue={q} placeholder="Zoek leverancier" className="pl-8" />
        </div>
        <NativeSelect name="categorie" defaultValue={categorie} className="w-52">
          <option value="">Alle soorten</option>
          {SUPPLIER_CATEGORIES.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </NativeSelect>
        <Button type="submit" variant="outline">
          Filter
        </Button>
      </form>

      {visible.length === 0 ? (
        <EmptyState>
          {suppliers.length === 0
            ? "Nog geen leveranciers. Voeg je eerste leverancier toe en leg daarna zijn offertes per jaar vast."
            : "Geen leveranciers gevonden."}
        </EmptyState>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {visible.map((supplier) => {
            const totals = new Map<number, number>();
            for (const quote of supplier.quotes) {
              totals.set(
                quote.festivalYear.year,
                (totals.get(quote.festivalYear.year) ?? 0) + effectiveCents(quote)
              );
            }
            const years = [...totals.keys()].sort((a, b) => b - a).slice(0, 3);
            const latest = years[0];
            const previous = years[1];
            const change =
              latest !== undefined && previous !== undefined
                ? percentChange(totals.get(previous)!, totals.get(latest)!)
                : null;

            return (
              <Link
                key={supplier.id}
                href={`/festivals/${festivalId}/leveranciers/${supplier.id}`}
                className="group flex flex-col gap-3 rounded-xl border border-border/60 bg-card p-4 transition-colors hover:border-primary/40 hover:shadow-sm"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate font-medium">{supplier.name}</p>
                    <Badge variant="secondary" className="mt-1">
                      {supplierCategoryLabel(supplier.category)}
                    </Badge>
                  </div>
                  {change !== null && change !== 0 && (
                    <span
                      className={
                        change > 0
                          ? "inline-flex items-center gap-1 text-xs font-medium text-rose-600 dark:text-rose-400"
                          : "inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400"
                      }
                      title={`Ten opzichte van ${previous}`}
                    >
                      {change > 0 ? <TrendingUp className="size-3.5" /> : <TrendingDown className="size-3.5" />}
                      {change > 0 ? "+" : ""}
                      {change}%
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  {supplier.contactName && <span>{supplier.contactName}</span>}
                  {supplier.phone && (
                    <span className="inline-flex items-center gap-1">
                      <Phone className="size-3" />
                      {supplier.phone}
                    </span>
                  )}
                  {supplier.email && (
                    <span className="inline-flex items-center gap-1">
                      <Mail className="size-3" />
                      {supplier.email}
                    </span>
                  )}
                </div>
                {years.length > 0 ? (
                  <div className="flex flex-wrap gap-2 border-t border-border/60 pt-3">
                    {years.map((year) => (
                      <div key={year} className="rounded-lg bg-muted/50 px-2.5 py-1.5">
                        <p className="text-[0.65rem] font-medium text-muted-foreground uppercase">{year}</p>
                        <p className="text-sm font-semibold tabular-nums">{formatEuro(totals.get(year))}</p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="border-t border-border/60 pt-3 text-xs text-muted-foreground">
                    Nog geen offertes
                  </p>
                )}
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
