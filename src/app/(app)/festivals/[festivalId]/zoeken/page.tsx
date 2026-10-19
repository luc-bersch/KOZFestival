import Link from "next/link";
import { CalendarClock, Gavel, ListChecks, Music, Package, Receipt, ScrollText, Search } from "lucide-react";
import { requireFestivalPage } from "@/lib/festivals/access";
import { searchFestival, type SearchHitType } from "@/lib/search/search";
import { queryTerms } from "@/lib/search/text";
import { PageHeader } from "@/components/common/PageHeader";
import { EmptyState } from "@/components/common/EmptyState";
import { Highlight } from "@/components/common/Highlight";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { formatDateShort } from "@/lib/format";

const TYPE_META: Record<SearchHitType, { label: string; icon: typeof Search }> = {
  meeting: { label: "Vergaderingen", icon: CalendarClock },
  decision: { label: "Besluiten", icon: Gavel },
  task: { label: "Taken", icon: ListChecks },
  supplier: { label: "Leveranciers", icon: Package },
  quote: { label: "Offertes", icon: Receipt },
  act: { label: "Artiesten", icon: Music },
  runitem: { label: "Draaiboek", icon: ScrollText },
};

export default async function SearchPage({
  params,
  searchParams,
}: {
  params: Promise<{ festivalId: string }>;
  searchParams: Promise<{ q?: string; type?: string }>;
}) {
  const { festivalId } = await params;
  const { q = "", type } = await searchParams;
  const { festival } = await requireFestivalPage(festivalId);

  const query = q.trim();
  const terms = queryTerms(query);
  const allHits = query ? await searchFestival(festivalId, query) : [];
  const counts = new Map<SearchHitType, number>();
  for (const hit of allHits) counts.set(hit.type, (counts.get(hit.type) ?? 0) + 1);
  const activeType = type && type in TYPE_META ? (type as SearchHitType) : null;
  const hits = activeType ? allHits.filter((h) => h.type === activeType) : allHits;

  const typeHref = (value: SearchHitType | null) =>
    `/festivals/${festivalId}/zoeken?q=${encodeURIComponent(query)}${value ? `&type=${value}` : ""}`;

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Zoeken"
        description="Doorzoek notulen, besluiten, taken, leveranciers, artiesten en draaiboeken — alle jaren tegelijk."
      />

      <form action={`/festivals/${festivalId}/zoeken`} className="flex gap-2">
        <div className="relative flex-1">
          <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            name="q"
            defaultValue={query}
            autoFocus={!query}
            placeholder="Bijv. geluid, toiletwagens, besluit over de line-up…"
            className="h-10 pl-9"
          />
        </div>
        <Button type="submit" size="lg">
          Zoeken
        </Button>
      </form>

      {query && allHits.length > 0 && (
        <div className="flex flex-wrap gap-2">
          <Link
            href={typeHref(null)}
            className={cn(
              "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
              !activeType ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted"
            )}
          >
            Alles ({allHits.length})
          </Link>
          {(Object.keys(TYPE_META) as SearchHitType[])
            .filter((t) => counts.has(t))
            .map((t) => (
              <Link
                key={t}
                href={typeHref(t)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                  activeType === t ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted"
                )}
              >
                {TYPE_META[t].label} ({counts.get(t)})
              </Link>
            ))}
        </div>
      )}

      {!query ? (
        <EmptyState>Typ een zoekterm om te beginnen. Meerdere woorden moeten allemaal voorkomen.</EmptyState>
      ) : hits.length === 0 ? (
        <EmptyState>Niets gevonden voor “{query}”.</EmptyState>
      ) : (
        <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
          {hits.map((hit) => {
            const Icon = TYPE_META[hit.type].icon;
            return (
              <Link
                key={`${hit.type}-${hit.id}`}
                href={hit.href}
                className="flex gap-3 px-4 py-3.5 transition-colors hover:bg-muted/50"
              >
                <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                  <Icon className="size-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">
                    <Highlight text={hit.title} terms={terms} />
                  </p>
                  {hit.snippet && (
                    <p className="mt-0.5 text-sm text-muted-foreground">
                      <Highlight text={hit.snippet} terms={terms} />
                    </p>
                  )}
                  <p className="mt-1 text-xs text-muted-foreground">
                    {hit.meta}
                    {hit.date && ` · ${formatDateShort(hit.date)}`}
                  </p>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
