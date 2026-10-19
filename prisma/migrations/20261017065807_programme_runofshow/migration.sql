-- CreateTable
CREATE TABLE "Stage" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "festivalYearId" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "sortOrder" INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT "Stage_festivalYearId_fkey" FOREIGN KEY ("festivalYearId") REFERENCES "FestivalYear" ("id") ON DELETE CASCADE ON UPDATE CASCADE
);

-- CreateTable
CREATE TABLE "Act" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "festivalYearId" TEXT NOT NULL,
    "stageId" TEXT,
    "name" TEXT NOT NULL,
    "date" DATETIME,
    "startTime" TEXT NOT NULL DEFAULT '',
    "endTime" TEXT NOT NULL DEFAULT '',
    "status" TEXT NOT NULL DEFAULT 'idea',
    "feeCents" INTEGER,
    "contactName" TEXT NOT NULL DEFAULT '',
    "email" TEXT NOT NULL DEFAULT '',
    "phone" TEXT NOT NULL DEFAULT '',
    "notes" TEXT NOT NULL DEFAULT '',
    "createdAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "Act_festivalYearId_fkey" FOREIGN KEY ("festivalYearId") REFERENCES "FestivalYear" ("id") ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "Act_stageId_fkey" FOREIGN KEY ("stageId") REFERENCES "Stage" ("id") ON DELETE SET NULL ON UPDATE CASCADE
);

-- CreateTable
CREATE TABLE "RunItem" (
    "id" TEXT NOT NULL PRIMARY KEY,
    "festivalYearId" TEXT NOT NULL,
    "date" DATETIME NOT NULL,
    "time" TEXT NOT NULL DEFAULT '',
    "endTime" TEXT NOT NULL DEFAULT '',
    "title" TEXT NOT NULL,
    "description" TEXT NOT NULL DEFAULT '',
    "kind" TEXT NOT NULL DEFAULT 'other',
    "responsibleId" TEXT,
    "actId" TEXT,
    "createdAt" DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "RunItem_festivalYearId_fkey" FOREIGN KEY ("festivalYearId") REFERENCES "FestivalYear" ("id") ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT "RunItem_responsibleId_fkey" FOREIGN KEY ("responsibleId") REFERENCES "FestivalMember" ("id") ON DELETE SET NULL ON UPDATE CASCADE,
    CONSTRAINT "RunItem_actId_fkey" FOREIGN KEY ("actId") REFERENCES "Act" ("id") ON DELETE SET NULL ON UPDATE CASCADE
);

-- CreateIndex
CREATE INDEX "Stage_festivalYearId_idx" ON "Stage"("festivalYearId");

-- CreateIndex
CREATE UNIQUE INDEX "Stage_festivalYearId_name_key" ON "Stage"("festivalYearId", "name");

-- CreateIndex
CREATE INDEX "Act_festivalYearId_idx" ON "Act"("festivalYearId");

-- CreateIndex
CREATE INDEX "RunItem_festivalYearId_date_idx" ON "RunItem"("festivalYearId", "date");
