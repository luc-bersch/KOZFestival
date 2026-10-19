import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { auth } from "@/lib/auth";
import { getAccessibleFestivalYear } from "@/lib/festivals/access";
import { getFormCatalog } from "@/lib/templates/data";
import { RevisionUploadFlow } from "@/components/wizard/RevisionUploadFlow";

export default async function UploadRevisionPage({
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
  if (templates.length === 0) {
    notFound();
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 p-6 md:p-8">
      <Link
        href={`/festivals/${festivalId}/${year}/vergunningen`}
        className="flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        Formulieren
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          Nieuwe versie uploaden &ndash; {municipality.name}
        </h1>
        <p className="mt-1 text-muted-foreground">
          Upload de nieuwste versie van een officieel formulier. We vergelijken de tekst met de
          vorige versie en nemen de bestaande velden over, zodat u alleen hoeft aan te passen wat
          veranderd is.
        </p>
      </div>

      <RevisionUploadFlow
        festivalId={festivalId}
        year={yearNumber}
        municipalityId={municipality.id}
        forms={templates.map((t) => ({
          formKey: t.formKey,
          title: t.title,
          version: t.version,
        }))}
      />
    </div>
  );
}
