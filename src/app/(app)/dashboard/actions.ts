"use server";

import { z } from "zod";
import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { ensureFestivalSetup } from "@/lib/festivals/access";

const createFestivalSchema = z.object({
  name: z.string().trim().min(1).max(200),
  year: z.coerce.number().int().min(2000).max(2100),
  municipalityId: z.string().trim().min(1),
});

export type CreateFestivalState = { error: string } | null;

export async function createFestivalAction(
  _prevState: CreateFestivalState,
  formData: FormData
): Promise<CreateFestivalState> {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  const parsed = createFestivalSchema.safeParse({
    name: formData.get("name"),
    year: formData.get("year"),
    municipalityId: formData.get("municipalityId"),
  });

  if (!parsed.success) {
    return { error: "invalidInput" };
  }

  const festival = await prisma.festival.create({
    data: {
      name: parsed.data.name,
      ownerId: session.user.id,
      municipalityId: parsed.data.municipalityId,
      years: {
        create: { year: parsed.data.year },
      },
    },
  });

  await ensureFestivalSetup(festival);

  redirect(`/festivals/${festival.id}`);
}
