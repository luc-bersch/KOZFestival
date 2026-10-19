-- CreateIndex
CREATE UNIQUE INDEX "FestivalMember_festivalId_userId_key" ON "FestivalMember"("festivalId", "userId");

-- CreateIndex
CREATE UNIQUE INDEX "TaskCategory_festivalId_name_key" ON "TaskCategory"("festivalId", "name");

