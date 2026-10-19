import type { Act, RunItem, Stage } from "@prisma/client";
import { isActStatus, type ActStatus } from "@/lib/programme/constants";
import { toDateInput } from "@/lib/format";

export interface StageDTO {
  id: string;
  name: string;
}

export interface ActDTO {
  id: string;
  name: string;
  stageId: string | null;
  date: string | null; // yyyy-mm-dd
  startTime: string;
  endTime: string;
  status: ActStatus;
  feeCents: number | null;
  contactName: string;
  email: string;
  phone: string;
  notes: string;
}

export interface RunItemDTO {
  id: string;
  date: string; // yyyy-mm-dd
  time: string;
  endTime: string;
  title: string;
  description: string;
  kind: string;
  responsibleId: string | null;
  actId: string | null;
}

export const toStageDTO = (stage: Stage): StageDTO => ({ id: stage.id, name: stage.name });

export function toActDTO(act: Act): ActDTO {
  return {
    id: act.id,
    name: act.name,
    stageId: act.stageId,
    date: act.date ? toDateInput(act.date) : null,
    startTime: act.startTime,
    endTime: act.endTime,
    status: isActStatus(act.status) ? act.status : "idea",
    feeCents: act.feeCents,
    contactName: act.contactName,
    email: act.email,
    phone: act.phone,
    notes: act.notes,
  };
}

export function toRunItemDTO(item: RunItem): RunItemDTO {
  return {
    id: item.id,
    date: toDateInput(item.date),
    time: item.time,
    endTime: item.endTime,
    title: item.title,
    description: item.description,
    kind: item.kind,
    responsibleId: item.responsibleId,
    actId: item.actId,
  };
}
