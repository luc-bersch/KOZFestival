import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft, ArrowRight, ClipboardList, Landmark, Upload } from "lucide-react";
import { auth } from "@/lib/auth";
import { getAccessibleFestivalYear } from "@/lib/festivals/access";
import { getFormCatalog } from "@/lib/templates/data";
import { prisma } from "@/lib/prisma";
import { Card, CardContent } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { StatusBadge, type FormStatus } from "@/components/dashboard/StatusBadge";

export default async function PermitsPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  const { festivalId, year } = await params;
  const yearNumber = Number(year);
  const festivalYear = await getAccessibleFestivalYear(festivalId, yearNumber, session.user.id);
  if (!festivalYear) {
    notFound();
  }

  const municipality = festivalYear.festival.municipality;
  const templates = await getFormCatalog(municipality.id);
  const submissions = await prisma.submission.findMany({
    where: {
      festivalYearId: festivalYear.id,
      formTemplateId: { in: templates.map((t) => t.id) },
    },
  });
  const statusByTemplateId = new Map(submissions.map((s) => [s.formTemplateId, s.status]));
  const doneCount = templates.filter(
    (t) => statusByTemplateId.get(t.id) === "ready"
  ).length;

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 p-6 md:p-8">
      <Link
        href={`/festivals/${festivalId}/${year}`}
        className="flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        {festivalYear.festival.name} {festivalYear.year}
      </Link>

      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Vergunningen</h1>
        <p className="mt-1 flex items-center gap-1.5 text-muted-foreground">
          <Landmark className="size-4" />
          Aanvragen bij {municipality.name} &middot; datums, locatie en organisatiegegevens worden
          automatisch overgenomen uit de festivalgegevens.
        </p>
      </div>

      {templates.length > 0 && (
        <div className="flex flex-col gap-1.5 rounded-xl border border-border/60 bg-card p-4">
          <div className="flex items-center justify-between text-sm">
            <span className="font-medium">Voortgang</span>
            <span className="text-muted-foreground">
              {doneCount}/{templates.length} formulieren gereed
            </span>
          </div>
          <Progress value={(doneCount / templates.length) * 100} className="h-1.5" />
        </div>
      )}

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Formulieren</h2>
        {templates.length === 0 ? (
          <Card className="border-dashed border-border/60 bg-transparent shadow-none">
            <CardContent className="py-8 text-center text-sm text-muted-foreground">
              Er zijn nog geen formulieren bekend voor {municipality.name}.
            </CardContent>
          </Card>
        ) : (
          <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
            {templates.map((template) => {
              const status = (statusByTemplateId.get(template.id) ?? "not-started") as FormStatus;
              return (
                <Link
                  key={template.id}
                  href={`/festivals/${festivalId}/${year}/${template.formKey}`}
                  className="group flex items-center justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-muted/50"
                >
                  <div className="flex items-center gap-3">
                    <div className="flex size-9 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                      <ClipboardList className="size-4" />
                    </div>
                    <p className="text-sm font-medium">{template.title}</p>
                  </div>
                  <div className="flex items-center gap-3">
                    <StatusBadge status={status} />
                    <ArrowRight className="size-4 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
                  </div>
                </Link>
              );
            })}
          </div>
        )}
      </section>

      <Link
        href={`/festivals/${festivalId}/${year}/upload-revision`}
        className="flex w-fit items-center gap-1.5 text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
      >
        <Upload className="size-3.5" />
        Nieuwe versie van een officieel formulier uploaden
      </Link>
    </div>
  );
}
