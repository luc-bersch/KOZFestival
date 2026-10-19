import { notFound, redirect } from "next/navigation";
import type { Prisma } from "@prisma/client";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { DEFAULT_CATEGORIES } from "@/lib/tasks/constants";

// A user can open a festival if they own it or are a (linked) team member.
export function festivalAccessWhere(userId: string): Prisma.FestivalWhereInput {
  return { OR: [{ ownerId: userId }, { members: { some: { userId } } }] };
}

// Links team members that were added by e-mail address before the person had
// an account. Runs on every authenticated page load; it's one indexed update.
export async function linkMembershipsByEmail(userId: string, email: string) {
  if (!email) return;
  await prisma.festivalMember.updateMany({
    where: { userId: null, email: email.toLowerCase() },
    data: { userId },
  });
}

// Makes sure the owner is listed as a team member and the festival has its
// default task categories. Idempotent and safe under concurrent renders.
export async function ensureFestivalSetup(festival: { id: string; ownerId: string }) {
  const [memberCount, categoryCount] = await Promise.all([
    prisma.festivalMember.count({ where: { festivalId: festival.id } }),
    prisma.taskCategory.count({ where: { festivalId: festival.id } }),
  ]);

  if (memberCount === 0) {
    const owner = await prisma.user.findUnique({ where: { id: festival.ownerId } });
    if (owner) {
      await prisma.festivalMember
        .upsert({
          where: { festivalId_userId: { festivalId: festival.id, userId: owner.id } },
          update: {},
          create: {
            festivalId: festival.id,
            userId: owner.id,
            name: owner.name ?? owner.email,
            email: owner.email.toLowerCase(),
            role: "owner",
          },
        })
        .catch(() => undefined);
    }
  }

  if (categoryCount === 0) {
    for (const [index, category] of DEFAULT_CATEGORIES.entries()) {
      await prisma.taskCategory
        .upsert({
          where: { festivalId_name: { festivalId: festival.id, name: category.name } },
          update: {},
          create: {
            festivalId: festival.id,
            name: category.name,
            color: category.color,
            sortOrder: index,
          },
        })
        .catch(() => undefined);
    }
  }
}

// Loads a festival the signed-in user may access, or null.
export async function getAccessibleFestival(festivalId: string, userId: string) {
  const festival = await prisma.festival.findFirst({
    where: { id: festivalId, ...festivalAccessWhere(userId) },
    include: { municipality: true },
  });
  if (festival) await ensureFestivalSetup(festival);
  return festival;
}

// Loads a festival year the user may access, or null.
export async function getAccessibleFestivalYear(
  festivalId: string,
  year: number,
  userId: string
) {
  const festivalYear = await prisma.festivalYear.findFirst({
    where: { festivalId, year, festival: festivalAccessWhere(userId) },
    include: { festival: { include: { municipality: true } } },
  });
  if (festivalYear) await ensureFestivalSetup(festivalYear.festival);
  return festivalYear;
}

// Page helper: requires a session and festival access, otherwise redirects
// to login / renders the 404 page.
export async function requireFestivalPage(festivalId: string) {
  const session = await auth();
  if (!session?.user) redirect("/login");
  const festival = await getAccessibleFestival(festivalId, session.user.id);
  if (!festival) notFound();
  const me = await prisma.festivalMember.findFirst({
    where: { festivalId, userId: session.user.id },
  });
  return { session, userId: session.user.id, festival, me };
}

export async function requireFestivalYearPage(festivalId: string, year: string) {
  const session = await auth();
  if (!session?.user) redirect("/login");
  const yearNumber = Number(year);
  if (!Number.isInteger(yearNumber)) notFound();
  const festivalYear = await getAccessibleFestivalYear(festivalId, yearNumber, session.user.id);
  if (!festivalYear) notFound();
  return { session, userId: session.user.id, festivalYear, festival: festivalYear.festival };
}

// Server-action helper: throws instead of redirecting.
export async function assertFestivalAccess(festivalId: string) {
  const session = await auth();
  if (!session?.user) throw new Error("Unauthorized");
  const festival = await prisma.festival.findFirst({
    where: { id: festivalId, ...festivalAccessWhere(session.user.id) },
  });
  if (!festival) throw new Error("Not found");
  return { session, userId: session.user.id, festival };
}
