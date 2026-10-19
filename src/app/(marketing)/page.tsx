import { ArrowRight, CalendarClock, ClipboardList, ListChecks, Package, Sparkles, Ticket } from "lucide-react";
import { getTranslations } from "next-intl/server";
import { auth } from "@/lib/auth";
import { LinkButton } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";

const features = [
  {
    icon: CalendarClock,
    title: "Vergaderingen & notulen",
    description:
      "Leg notulen en besluiten per vergadering vast en zoek ze jaren later in één keer terug.",
  },
  {
    icon: ListChecks,
    title: "Eén takenlijst voor het team",
    description:
      "Taken komen uit vergaderingen, krijgen een persoon of werkgroep, en zijn pas klaar als ze zijn afgevinkt.",
  },
  {
    icon: Ticket,
    title: "Tickets & planning",
    description: "Datums, tijden en ticketfases op één plek — de basis voor al het andere.",
  },
  {
    icon: Package,
    title: "Leveranciers & offertes",
    description: "Offertes per jaar naast elkaar: zie meteen wat een leverancier dit jaar méér kost.",
  },
  {
    icon: ClipboardList,
    title: "Vergunningen zonder rompslomp",
    description:
      "Aanvraagformulieren worden automatisch gevuld met je festivalgegevens en die van vorig jaar.",
  },
];

export default async function Home() {
  const [session, t] = await Promise.all([auth(), getTranslations("common")]);

  return (
    <main className="flex flex-1 flex-col">
      <section className="relative overflow-hidden">
        <div
          className="pointer-events-none absolute inset-0 -z-10"
          style={{
            background:
              "radial-gradient(60% 50% at 50% 0%, color-mix(in oklch, var(--primary) 18%, transparent), transparent)",
          }}
        />
        <div className="mx-auto flex max-w-4xl flex-col items-center gap-6 px-6 pt-24 pb-20 text-center">
          <Badge variant="secondary" className="gap-1.5 rounded-full px-3 py-1">
            <Sparkles className="size-3.5" />
            Voor festival- en evenementenorganisatoren
          </Badge>
          <h1 className="text-balance text-5xl font-semibold tracking-tight sm:text-6xl">
            Je festival organiseren,{" "}
            <span className="bg-gradient-to-r from-primary to-accent-foreground bg-clip-text text-transparent">
              zonder de chaos
            </span>
          </h1>
          <p className="max-w-xl text-balance text-lg text-muted-foreground">
            {t("appName")} is de werkruimte van je festivalteam: vergaderingen, taken, tickets,
            leveranciers en vergunningen — met alles van vorig jaar binnen handbereik.
          </p>
          <div className="mt-2 flex flex-wrap items-center justify-center gap-3">
            <LinkButton size="lg" href={session?.user ? "/dashboard" : "/signup"}>
              {session?.user ? t("dashboard") : "Gratis starten"}
              <ArrowRight className="size-4" />
            </LinkButton>
            {!session?.user && (
              <LinkButton size="lg" variant="outline" href="/login">
                {t("signIn")}
              </LinkButton>
            )}
          </div>
        </div>
      </section>

      <section className="mx-auto grid w-full max-w-5xl gap-4 px-6 pb-24 sm:grid-cols-2 lg:grid-cols-3">
        {features.map((feature) => (
          <Card key={feature.title} className="border-border/60 bg-card/60">
            <CardContent className="flex flex-col gap-3 pt-2">
              <div className="flex size-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                <feature.icon className="size-5" />
              </div>
              <h3 className="font-medium">{feature.title}</h3>
              <p className="text-sm text-muted-foreground">{feature.description}</p>
            </CardContent>
          </Card>
        ))}
      </section>
    </main>
  );
}
