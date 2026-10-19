import Link from "next/link";
import { redirect } from "next/navigation";
import {
  ArrowRight,
  CalendarRange,
  ClipboardList,
  Landmark,
  ListChecks,
  PartyPopper,
} from "lucide-react";
import { auth } from "@/lib/auth";
import { getDashboardData } from "@/lib/dashboard/data";
import { getMunicipalities } from "@/lib/templates/data";
import { getOpenTasks, getUpcomingMeetings } from "@/lib/festivals/overview";
import { OpenTasksCard, UpcomingMeetingsCard } from "@/components/festival/widgets";
import { StatCard } from "@/components/dashboard/StatCard";
import { StatusBadge } from "@/components/dashboard/StatusBadge";
import { NewFestivalForm } from "@/components/NewFestivalForm";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";

export default async function DashboardPage() {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  const [data, municipalities] = await Promise.all([
    getDashboardData(session.user.id),
    getMunicipalities(),
  ]);
  const [allOpenTasks, meetings] = await Promise.all([
    getOpenTasks(data.festivalIds),
    getUpcomingMeetings(data.festivalIds, 4),
  ]);
  const myTasks = allOpenTasks.filter((t) => t.assignee?.userId === session.user.id);
  const doneForms = data.yearSummaries.reduce((sum, y) => sum + y.doneForms, 0);
  const firstName = session.user.name?.split(" ")[0];

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 p-6 md:p-8">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          {firstName ? `Welkom terug, ${firstName}` : "Welkom terug"}
        </h1>
        <p className="mt-1 text-muted-foreground">
          Hier is een overzicht van je festivals, taken en vergaderingen.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Festivals" value={data.festivalCount} icon={PartyPopper} />
        <StatCard
          label="Openstaande taken"
          value={allOpenTasks.length}
          icon={ListChecks}
          tone={allOpenTasks.length > 0 ? "warning" : "success"}
        />
        <StatCard label="Formulieren gereed" value={doneForms} icon={ClipboardList} tone="success" />
      </div>

      <section className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <OpenTasksCard
          tasks={myTasks.slice(0, 8)}
          total={myTasks.length}
          title="Mijn taken"
          showFestival={data.festivalCount > 1}
        />
        <UpcomingMeetingsCard meetings={meetings} showFestival={data.festivalCount > 1} />
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Vergunningen nog te doen</h2>
        {data.openTasks.length === 0 ? (
          <Card className="border-dashed border-border/60 bg-transparent shadow-none">
            <CardContent className="py-8 text-center text-sm text-muted-foreground">
              Alle vergunningformulieren zijn gereed — mooi bezig! 🎉
            </CardContent>
          </Card>
        ) : (
          <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
            {data.openTasks.map((task) => (
              <Link
                key={`${task.festivalId}-${task.year}-${task.formKey}`}
                href={`/festivals/${task.festivalId}/${task.year}/${task.formKey}`}
                className="group flex items-center justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-muted/50"
              >
                <div className="flex items-center gap-3">
                  <div className="flex size-9 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                    <ClipboardList className="size-4" />
                  </div>
                  <div>
                    <p className="text-sm font-medium">{task.formTitle}</p>
                    <p className="text-xs text-muted-foreground">
                      {task.festivalName} &middot; {task.year} &middot; {task.municipalityName}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <StatusBadge status={task.status} />
                  <ArrowRight className="size-4 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
                </div>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Mijn festivals</h2>
        {data.festivalCount === 0 ? (
          <Card className="border-dashed border-border/60 bg-transparent shadow-none">
            <CardContent className="py-8 text-center text-sm text-muted-foreground">
              Je hebt nog geen festival toegevoegd. Maak er hieronder een aan.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {Object.values(
              data.yearSummaries.reduce<
                Record<
                  string,
                  {
                    festivalId: string;
                    festivalName: string;
                    municipalityName: string;
                    years: typeof data.yearSummaries;
                  }
                >
              >((acc, y) => {
                acc[y.festivalId] ??= {
                  festivalId: y.festivalId,
                  festivalName: y.festivalName,
                  municipalityName: y.municipalityName,
                  years: [],
                };
                acc[y.festivalId].years.push(y);
                return acc;
              }, {})
            ).map((festival) => (
              <Link key={festival.festivalId} href={`/festivals/${festival.festivalId}`}>
                <Card className="h-full border-border/60 transition-colors hover:border-primary/40 hover:shadow-md">
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <PartyPopper className="size-4 text-primary" />
                      {festival.festivalName}
                    </CardTitle>
                    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Landmark className="size-3.5" />
                      {festival.municipalityName}
                    </p>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-3">
                    {festival.years.map((y) => (
                      <div key={y.year} className="flex flex-col gap-1.5">
                        <div className="flex items-center justify-between text-sm">
                          <span className="flex items-center gap-1.5 text-muted-foreground">
                            <CalendarRange className="size-3.5" />
                            {y.year}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {y.totalForms > 0 ? `${y.doneForms}/${y.totalForms} gereed` : "Nog niet gestart"}
                          </span>
                        </div>
                        <Progress
                          value={y.totalForms > 0 ? (y.doneForms / y.totalForms) * 100 : 0}
                          className="h-1.5"
                        />
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section id="nieuw-festival" className="scroll-mt-20">
        <Card className="border-border/60">
          <CardHeader>
            <CardTitle className="text-base">Nieuw festival</CardTitle>
          </CardHeader>
          <CardContent>
            <NewFestivalForm municipalities={municipalities} />
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
