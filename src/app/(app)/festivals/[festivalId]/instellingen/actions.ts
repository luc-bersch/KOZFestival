"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { CATEGORY_COLORS } from "@/lib/tasks/constants";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

export type SettingsResult = { error: string } | { ok: true };

// --- Team -----------------------------------------------------------------

const memberSchema = z.object({
  name: z.string().trim().min(1).max(200),
  email: z.string().trim().toLowerCase().email().or(z.literal("")).optional().default(""),
});

async function assertOwner(festivalId: string) {
  const access = await assertFestivalAccess(festivalId);
  if (access.festival.ownerId !== access.userId) {
    throw new Error("Alleen de eigenaar kan het team beheren.");
  }
  return access;
}

export async function addMemberAction(
  festivalId: string,
  input: z.input<typeof memberSchema>
): Promise<SettingsResult> {
  await assertOwner(festivalId);
  const parsed = memberSchema.safeParse(input);
  if (!parsed.success) return { error: "Vul een naam in (en een geldig e-mailadres, of laat het leeg)." };
  const { name, email } = parsed.data;

  if (email) {
    const duplicate = await prisma.festivalMember.findFirst({ where: { festivalId, email } });
    if (duplicate) return { error: "Dit e-mailadres staat al in het team." };
  }

  // If the person already has an account, link it right away.
  const user = email ? await prisma.user.findUnique({ where: { email } }) : null;
  if (user) {
    const already = await prisma.festivalMember.findFirst({ where: { festivalId, userId: user.id } });
    if (already) return { error: "Deze persoon zit al in het team." };
  }

  await prisma.festivalMember.create({
    data: { festivalId, name, email: email || null, userId: user?.id ?? null, role: "member" },
  });
  refresh(festivalId);
  return { ok: true };
}

export async function updateMemberAction(
  memberId: string,
  input: z.input<typeof memberSchema>
): Promise<SettingsResult> {
  const member = await prisma.festivalMember.findUnique({ where: { id: memberId } });
  if (!member) throw new Error("Not found");
  await assertOwner(member.festivalId);
  const parsed = memberSchema.safeParse(input);
  if (!parsed.success) return { error: "Ongeldige naam of e-mailadres." };

  await prisma.festivalMember.update({
    where: { id: memberId },
    data: {
      name: parsed.data.name,
      // Changing the e-mail of an account-linked member would not change
      // their login, so only unlinked members can be re-addressed.
      ...(member.userId ? {} : { email: parsed.data.email || null }),
    },
  });
  refresh(member.festivalId);
  return { ok: true };
}

export async function removeMemberAction(memberId: string): Promise<SettingsResult> {
  const member = await prisma.festivalMember.findUnique({
    where: { id: memberId },
    include: { festival: true },
  });
  if (!member) throw new Error("Not found");
  await assertOwner(member.festivalId);
  if (member.userId === member.festival.ownerId) {
    return { error: "De eigenaar kan niet uit het team worden verwijderd." };
  }
  await prisma.festivalMember.delete({ where: { id: memberId } });
  refresh(member.festivalId);
  return { ok: true };
}

// --- Task categories ------------------------------------------------------

const categorySchema = z.object({
  name: z.string().trim().min(1).max(100),
  color: z.string().refine((c) => c in CATEGORY_COLORS),
});

export async function addCategoryAction(
  festivalId: string,
  input: z.input<typeof categorySchema>
): Promise<SettingsResult> {
  await assertFestivalAccess(festivalId);
  const parsed = categorySchema.safeParse(input);
  if (!parsed.success) return { error: "Geef de categorie een naam." };

  const exists = await prisma.taskCategory.findFirst({
    where: { festivalId, name: parsed.data.name },
  });
  if (exists) return { error: "Deze categorie bestaat al." };

  const count = await prisma.taskCategory.count({ where: { festivalId } });
  await prisma.taskCategory.create({ data: { festivalId, ...parsed.data, sortOrder: count } });
  refresh(festivalId);
  return { ok: true };
}

export async function updateCategoryAction(
  categoryId: string,
  input: z.input<typeof categorySchema>
): Promise<SettingsResult> {
  const category = await prisma.taskCategory.findUnique({ where: { id: categoryId } });
  if (!category) throw new Error("Not found");
  await assertFestivalAccess(category.festivalId);
  const parsed = categorySchema.safeParse(input);
  if (!parsed.success) return { error: "Ongeldige categorie." };

  const clash = await prisma.taskCategory.findFirst({
    where: { festivalId: category.festivalId, name: parsed.data.name, id: { not: categoryId } },
  });
  if (clash) return { error: "Deze categorie bestaat al." };

  await prisma.taskCategory.update({ where: { id: categoryId }, data: parsed.data });
  refresh(category.festivalId);
  return { ok: true };
}

export async function deleteCategoryAction(categoryId: string): Promise<SettingsResult> {
  const category = await prisma.taskCategory.findUnique({ where: { id: categoryId } });
  if (!category) throw new Error("Not found");
  await assertFestivalAccess(category.festivalId);
  await prisma.taskCategory.delete({ where: { id: categoryId } });
  refresh(category.festivalId);
  return { ok: true };
}
