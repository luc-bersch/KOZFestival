import Link from "next/link";
import { notFound } from "next/navigation";
import { ExternalLink, Mail, Phone, TrendingDown, TrendingUp, User } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { SupplierDialog } from "@/components/suppliers/SupplierDialog";
import { QuoteList } from "@/components/suppliers/QuoteList";
import { DeleteSupplierButton } from "@/components/suppliers/DeleteSupplierButton";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { supplierCategoryLabel } from "@/lib/tasks/constants";
import { effectiveCents, percentChange, toQuoteItem, toSupplierDTO } from "@/lib/suppliers/dto";
import { formatEuro } from "@/lib/format";

export default async function SupplierPage({
  params,
}: {
  params: Promise<{ festivalId: string; supplierId: string }>;
}) {
  const { festivalId, supplierId } = await params;
  const { festival } = await requireFestivalPage(festivalId);

  const supplier = await prisma.supplier.findFirst({
    where: { id: supplierId, festivalId },
    include: {
      quotes: {
        include: { festivalYear: true, supplier: true, file: true },
        orderBy: [{ createdAt: "desc" }],
      },
    },
  });
  if (!supplier) notFound();

  const years = await prisma.festivalYear.findMany({
    where: { festivalId },
    orderBy: { year: "desc" },
  });

  const quotes = supplier.quotes
    .map(toQuoteItem)
    .sort((a, b) => b.year - a.year || a.description.localeCompare(b.description, "nl"));

  const totals = new Map<number, { total: number; count: number }>();
  for (const quote of supplier.quotes) {
    const entry = totals.get(quote.festivalYear.year) ?? { total: 0, count: 0 };
    entry.total += effectiveCents(quote);
    entry.count += 1;
    totals.set(quote.festivalYear.year, entry);
  }
  const history = [...totals.entries()].sort((a, b) => a[0] - b[0]);

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title={supplier.name}
        description={<Badge variant="secondary">{supplierCategoryLabel(supplier.category)}</Badge>}
        back={{ href: `/festivals/${festivalId}/leveranciers`, label: "Alle leveranciers" }}
        actions={
          <>
            <SupplierDialog festivalId={festivalId} supplier={toSupplierDTO(supplier)} />
            <DeleteSupplierButton festivalId={festivalId} supplierId={supplier.id} />
          </>
        }
      />

      {(supplier.contactName || supplier.email || supplier.phone || supplier.website || supplier.notes) && (
        <Card className="border-border/60">
          <CardContent className="flex flex-col gap-3">
            <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
              {supplier.contactName && (
                <span className="inline-flex items-center gap-1.5">
                  <User className="size-3.5 text-muted-foreground" />
                  {supplier.contactName}
                </span>
              )}
              {supplier.phone && (
                <a href={`tel:${supplier.phone}`} className="inline-flex items-center gap-1.5 hover:underline">
                  <Phone className="size-3.5 text-muted-foreground" />
                  {supplier.phone}
                </a>
              )}
              {supplier.email && (
                <a href={`mailto:${supplier.email}`} className="inline-flex items-center gap-1.5 hover:underline">
                  <Mail className="size-3.5 text-muted-foreground" />
                  {supplier.email}
                </a>
              )}
              {supplier.website && (
                <a
                  href={supplier.website.startsWith("http") ? supplier.website : `https://${supplier.website}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 hover:underline"
                >
                  <ExternalLink className="size-3.5 text-muted-foreground" />
                  {supplier.website}
                </a>
              )}
            </div>
            {supplier.notes && <p className="text-sm whitespace-pre-wrap text-muted-foreground">{supplier.notes}</p>}
          </CardContent>
        </Card>
      )}

      {history.length > 0 && (
        <Card className="border-border/60">
          <CardHeader>
            <CardTitle className="text-base">Prijsontwikkeling</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap gap-3">
              {history.map(([year, entry], index) => {
                const previous = index > 0 ? history[index - 1][1].total : null;
                const change = previous !== null ? percentChange(previous, entry.total) : null;
                return (
                  <div key={year} className="min-w-32 rounded-xl border border-border/60 bg-muted/30 px-4 py-3">
                    <p className="text-xs font-medium text-muted-foreground">{year}</p>
                    <p className="text-lg font-semibold tabular-nums">{formatEuro(entry.total)}</p>
                    <p className="text-xs text-muted-foreground">
                      {entry.count} {entry.count === 1 ? "offerte" : "offertes"}
                      {change !== null && change !== 0 && (
                        <span
                          className={
                            change > 0
                              ? "ml-2 inline-flex items-center gap-0.5 font-medium text-rose-600 dark:text-rose-400"
                              : "ml-2 inline-flex items-center gap-0.5 font-medium text-emerald-600 dark:text-emerald-400"
                          }
                        >
                          {change > 0 ? <TrendingUp className="size-3" /> : <TrendingDown className="size-3" />}
                          {change > 0 ? "+" : ""}
                          {change}%
                        </span>
                      )}
                    </p>
                  </div>
                );
              })}
            </div>
            <p className="mt-3 text-xs text-muted-foreground">
              Totaal per jaar excl. btw: definitieve factuur als bekend, anders het offertebedrag.
              Afgewezen offertes tellen niet mee.
            </p>
          </CardContent>
        </Card>
      )}

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Offertes</h2>
        {years.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Maak eerst een editie aan om offertes aan te koppelen.{" "}
            <Link href={`/festivals/${festivalId}`} className="underline">
              Naar het festival
            </Link>
          </p>
        ) : (
          <QuoteList
            quotes={quotes}
            years={years.map((y) => ({ id: y.id, year: y.year }))}
            supplierId={supplier.id}
            defaultYearId={years[0].id}
          />
        )}
      </section>
    </div>
  );
}
