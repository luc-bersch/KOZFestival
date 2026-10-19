import { Banknote, Hourglass, Music, Receipt, Scale } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalYearPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { StatCard } from "@/components/dashboard/StatCard";
import { QuoteList } from "@/components/suppliers/QuoteList";
import { effectiveCents, toQuoteItem } from "@/lib/suppliers/dto";
import { formatEuro } from "@/lib/format";

export default async function CostsPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);

  const [quotes, suppliers, years, phases, previousYear, acts] = await Promise.all([
    prisma.quote.findMany({
      where: { festivalYearId: festivalYear.id },
      include: { festivalYear: true, supplier: true, file: true },
      orderBy: [{ createdAt: "desc" }],
    }),
    prisma.supplier.findMany({ where: { festivalId }, orderBy: { name: "asc" } }),
    prisma.festivalYear.findMany({ where: { festivalId }, orderBy: { year: "desc" } }),
    prisma.ticketPhase.findMany({ where: { festivalYearId: festivalYear.id } }),
    prisma.festivalYear.findFirst({
      where: { festivalId, year: { lt: festivalYear.year } },
      orderBy: { year: "desc" },
      include: { quotes: true },
    }),
    prisma.act.findMany({
      where: { festivalYearId: festivalYear.id, status: { in: ["confirmed", "contracted"] } },
    }),
  ]);
  const artistFees = acts.reduce((s, a) => s + (a.feeCents ?? 0), 0);

  const committed = quotes.filter((q) => q.status === "accepted").reduce((s, q) => s + effectiveCents(q), 0);
  const pending = quotes
    .filter((q) => q.status === "received" || q.status === "requested")
    .reduce((s, q) => s + q.amountCents, 0);
  const revenueForecast = phases.reduce((s, p) => s + (p.quantity ?? p.sold) * p.priceCents, 0);
  const previousCommitted =
    previousYear?.quotes.filter((q) => q.status === "accepted").reduce((s, q) => s + effectiveCents(q), 0) ?? 0;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={`${festival.name} ${festivalYear.year}`}
        title="Offertes & kosten"
        description="Alle offertes van deze editie op één plek. Alleen akkoord gegeven offertes tellen als vaste kosten."
        back={{ href: `/festivals/${festivalId}/${year}`, label: `${festival.name} ${festivalYear.year}` }}
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Akkoord (excl. btw)" value={formatEuro(committed)} icon={Receipt} tone="success" />
        <StatCard label="Artiestengages (bevestigd)" value={formatEuro(artistFees)} icon={Music} tone="success" />
        <StatCard label="Nog in afwachting" value={formatEuro(pending)} icon={Hourglass} tone="warning" />
        <StatCard label="Verwachte ticketomzet" value={formatEuro(revenueForecast)} icon={Banknote} />
        <StatCard
          label="Indicatief resultaat"
          value={formatEuro(revenueForecast - committed - artistFees)}
          icon={Scale}
          tone={revenueForecast - committed - artistFees >= 0 ? "success" : "warning"}
        />
      </div>
      <p className="-mt-3 text-sm text-muted-foreground">
        Indicatie op basis van akkoord gegeven offertes, bevestigde artiestengages en de potentiële ticketomzet — nog zonder sponsoring,
        horeca-inkomsten en overige kosten.
        {previousYear && previousCommitted > 0 &&
          ` Vorig jaar (${previousYear.year}) was ${formatEuro(previousCommitted)} akkoord.`}
      </p>

      {suppliers.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/60 px-4 py-8 text-center text-sm text-muted-foreground">
          Voeg eerst een leverancier toe onder <strong>Leveranciers</strong>, daarna kun je hier offertes leggen.
        </p>
      ) : (
        <QuoteList
          quotes={quotes.map(toQuoteItem)}
          years={years.map((y) => ({ id: y.id, year: y.year }))}
          supplierOptions={suppliers.map((s) => ({ id: s.id, name: s.name }))}
          defaultYearId={festivalYear.id}
          showSupplier
        />
      )}
    </div>
  );
}
