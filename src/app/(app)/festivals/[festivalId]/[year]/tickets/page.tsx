import { Banknote, Ticket, TrendingUp, Users } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalYearPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { StatCard } from "@/components/dashboard/StatCard";
import { TicketPhases } from "@/components/tickets/TicketPhases";
import { formatEuro, toDateInput } from "@/lib/format";

export default async function TicketsPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);

  const [phases, previousYear] = await Promise.all([
    prisma.ticketPhase.findMany({
      where: { festivalYearId: festivalYear.id },
      orderBy: [{ salesStart: "asc" }, { sortOrder: "asc" }],
    }),
    prisma.festivalYear.findFirst({
      where: { festivalId, year: { lt: festivalYear.year } },
      orderBy: { year: "desc" },
      include: { ticketPhases: true },
    }),
  ]);

  const totalCapacity = phases.reduce((sum, p) => sum + (p.quantity ?? 0), 0);
  const totalSold = phases.reduce((sum, p) => sum + p.sold, 0);
  const revenue = phases.reduce((sum, p) => sum + p.sold * p.priceCents, 0);
  const potential = phases.reduce((sum, p) => sum + (p.quantity ?? p.sold) * p.priceCents, 0);

  const previousSold = previousYear?.ticketPhases.reduce((sum, p) => sum + p.sold, 0) ?? 0;
  const previousRevenue =
    previousYear?.ticketPhases.reduce((sum, p) => sum + p.sold * p.priceCents, 0) ?? 0;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={`${festival.name} ${festivalYear.year}`}
        title="Tickets"
        description="Ticketfases met prijs, aantal en verkoopperiode — en hoeveel er al verkocht is."
        back={{ href: `/festivals/${festivalId}/${year}`, label: `${festival.name} ${festivalYear.year}` }}
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label={totalCapacity > 0 ? `Verkocht van ${totalCapacity}` : "Verkocht"}
          value={totalSold}
          icon={Ticket}
        />
        <StatCard label="Omzet tot nu toe" value={formatEuro(revenue)} icon={Banknote} tone="success" />
        <StatCard label="Potentiële omzet" value={formatEuro(potential)} icon={TrendingUp} />
        <StatCard
          label={previousYear ? `Verkocht in ${previousYear.year}` : "Vorig jaar"}
          value={previousYear ? previousSold : "–"}
          icon={Users}
        />
      </div>
      {previousYear && previousRevenue > 0 && (
        <p className="-mt-3 text-sm text-muted-foreground">
          Omzet {previousYear.year}: {formatEuro(previousRevenue)}
          {revenue > 0 &&
            ` · dit jaar staat op ${Math.round((revenue / previousRevenue) * 100)}% daarvan`}
        </p>
      )}

      <TicketPhases
        festivalYearId={festivalYear.id}
        phases={phases.map((p) => ({
          id: p.id,
          name: p.name,
          priceCents: p.priceCents,
          quantity: p.quantity,
          sold: p.sold,
          salesStart: p.salesStart ? toDateInput(p.salesStart) : null,
          salesEnd: p.salesEnd ? toDateInput(p.salesEnd) : null,
          notes: p.notes,
        }))}
        copyFrom={
          previousYear && previousYear.ticketPhases.length > 0
            ? { id: previousYear.id, year: previousYear.year }
            : null
        }
      />
    </div>
  );
}
