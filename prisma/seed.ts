import { randomUUID } from "node:crypto";
import bcrypt from "bcryptjs";
import { PrismaClient } from "@prisma/client";
import {
  deurneModelCFormKey,
  deurneModelCStructure,
  deurneModelCSourceText,
  deurneModelCTitle,
} from "../src/lib/templates/seed-data/deurne-model-c";
import {
  deurneVeiligheidsplanFormKey,
  deurneVeiligheidsplanStructure,
  deurneVeiligheidsplanSourceText,
  deurneVeiligheidsplanTitle,
} from "../src/lib/templates/seed-data/deurne-veiligheidsplan";
import {
  deurneEvenementenvergunningFormKey,
  deurneEvenementenvergunningStructure,
  deurneEvenementenvergunningSourceText,
  deurneEvenementenvergunningTitle,
} from "../src/lib/templates/seed-data/deurne-evenementenvergunning";

const prisma = new PrismaClient();

async function main() {
  // Attribution account for hand-seeded templates. Not meant to be logged
  // into — password is a random, never-shared value.
  const seedUser = await prisma.user.upsert({
    where: { email: "system@internal.local" },
    update: {},
    create: {
      email: "system@internal.local",
      name: "Systeem (seed data)",
      passwordHash: await bcrypt.hash(randomUUID(), 12),
    },
  });

  const deurne = await prisma.municipality.upsert({
    where: { slug: "deurne" },
    update: {},
    create: { name: "Deurne", slug: "deurne" },
  });

  const forms: Array<{
    formKey: string;
    title: string;
    structure: unknown;
    sourceText: string[];
  }> = [
    {
      formKey: deurneModelCFormKey,
      title: deurneModelCTitle,
      structure: deurneModelCStructure,
      sourceText: deurneModelCSourceText,
    },
    {
      formKey: deurneVeiligheidsplanFormKey,
      title: deurneVeiligheidsplanTitle,
      structure: deurneVeiligheidsplanStructure,
      sourceText: deurneVeiligheidsplanSourceText,
    },
    {
      formKey: deurneEvenementenvergunningFormKey,
      title: deurneEvenementenvergunningTitle,
      structure: deurneEvenementenvergunningStructure,
      sourceText: deurneEvenementenvergunningSourceText,
    },
  ];

  for (const form of forms) {
    const existing = await prisma.formTemplate.findUnique({
      where: {
        municipalityId_formKey_version: {
          municipalityId: deurne.id,
          formKey: form.formKey,
          version: 1,
        },
      },
    });

    if (existing) {
      console.log(`Skipping ${form.formKey} v1 (already seeded)`);
      continue;
    }

    await prisma.formTemplate.create({
      data: {
        municipalityId: deurne.id,
        formKey: form.formKey,
        version: 1,
        title: form.title,
        structure: form.structure as object,
        sourceText: form.sourceText,
        createdById: seedUser.id,
      },
    });
    console.log(`Seeded ${form.formKey} v1`);
  }
}

main()
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  })
  .finally(async () => {
    await prisma.$disconnect();
  });
