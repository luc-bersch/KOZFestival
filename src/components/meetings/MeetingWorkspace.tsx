"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import {
  Check,
  CheckCircle2,
  CircleDashed,
  Gavel,
  Loader2,
  Pencil,
  Plus,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { MeetingTasksPanel } from "@/components/meetings/MeetingTasksPanel";
import { MemberAvatar } from "@/components/common/MemberAvatar";
import type { CategoryDTO, MemberDTO, TaskDTO } from "@/lib/tasks/dto";
import {
  addDecisionAction,
  deleteDecisionAction,
  deleteMeetingAction,
  saveMeetingTextAction,
  setAttendeeAction,
  updateDecisionAction,
  updateMeetingDetailsAction,
} from "@/app/(app)/festivals/[festivalId]/vergaderingen/actions";

export interface MeetingDTO {
  id: string;
  title: string;
  date: string; // yyyy-mm-ddThh:mm
  location: string;
  agenda: string;
  notes: string;
  status: "planned" | "held";
  festivalYearId: string | null;
}

export interface DecisionDTO {
  id: string;
  text: string;
}

interface Props {
  festivalId: string;
  meeting: MeetingDTO;
  decisions: DecisionDTO[];
  members: MemberDTO[];
  presentMemberIds: string[];
  years: { id: string; year: number }[];
  tasks: TaskDTO[];
  categories: CategoryDTO[];
}

export function MeetingWorkspace(props: Props) {
  const { festivalId, meeting, tasks, categories, members } = props;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="flex min-w-0 flex-col gap-6">
        <DetailsCard {...props} />
        <TextCard meetingId={meeting.id} agenda={meeting.agenda} notes={meeting.notes} />
        <DecisionsCard meetingId={meeting.id} decisions={props.decisions} />
      </div>
      <div className="flex min-w-0 flex-col gap-6">
        <AttendeesCard
          meetingId={meeting.id}
          members={members}
          presentMemberIds={props.presentMemberIds}
        />
        <MeetingTasksPanel
          festivalId={festivalId}
          meetingId={meeting.id}
          tasks={tasks}
          categories={categories}
          members={members}
        />
      </div>
    </div>
  );
}

function DetailsCard({ festivalId, meeting, years }: Props) {
  const router = useRouter();
  const [title, setTitle] = useState(meeting.title);
  const [date, setDate] = useState(meeting.date);
  const [location, setLocation] = useState(meeting.location);
  const [yearId, setYearId] = useState(meeting.festivalYearId ?? "");
  const [status, setStatus] = useState(meeting.status);
  const [isPending, startTransition] = useTransition();
  const [saved, setSaved] = useState(false);

  const dirty =
    title !== meeting.title ||
    date !== meeting.date ||
    location !== meeting.location ||
    yearId !== (meeting.festivalYearId ?? "") ||
    status !== meeting.status;

  function save(nextStatus = status) {
    startTransition(async () => {
      await updateMeetingDetailsAction(meeting.id, {
        title,
        date,
        location,
        festivalYearId: yearId || null,
        status: nextStatus,
      });
      setStatus(nextStatus);
      setSaved(true);
    });
  }

  function remove() {
    if (!window.confirm("Deze vergadering inclusief notulen en besluiten verwijderen?")) return;
    startTransition(async () => {
      await deleteMeetingAction(meeting.id);
      router.push(`/festivals/${festivalId}/vergaderingen`);
    });
  }

  return (
    <Card className="border-border/60">
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <Input
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              setSaved(false);
            }}
            aria-label="Titel"
            className="h-10 min-w-0 flex-1 border-transparent px-1 text-xl font-semibold shadow-none hover:border-input focus-visible:border-ring md:text-xl"
          />
          {status === "held" ? (
            <Badge
              variant="outline"
              className="gap-1 border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400"
            >
              <CheckCircle2 />
              Gehouden
            </Badge>
          ) : (
            <Badge variant="outline" className="gap-1">
              <CircleDashed />
              Gepland
            </Badge>
          )}
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="m-date">Datum en tijd</Label>
            <Input
              id="m-date"
              type="datetime-local"
              value={date}
              onChange={(e) => {
                setDate(e.target.value);
                setSaved(false);
              }}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="m-location">Locatie</Label>
            <Input
              id="m-location"
              value={location}
              placeholder="Optioneel"
              onChange={(e) => {
                setLocation(e.target.value);
                setSaved(false);
              }}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="m-year">Editie</Label>
            <NativeSelect
              id="m-year"
              value={yearId}
              onChange={(e) => {
                setYearId(e.target.value);
                setSaved(false);
              }}
            >
              <option value="">Algemeen</option>
              {years.map((y) => (
                <option key={y.id} value={y.id}>
                  {y.year}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" disabled={isPending || !dirty} onClick={() => save()}>
            {isPending && <Loader2 className="animate-spin" />}
            Details opslaan
          </Button>
          {status === "planned" ? (
            <Button type="button" variant="outline" disabled={isPending} onClick={() => save("held")}>
              <CheckCircle2 />
              Markeer als gehouden
            </Button>
          ) : (
            <Button type="button" variant="ghost" disabled={isPending} onClick={() => save("planned")}>
              Terugzetten naar gepland
            </Button>
          )}
          {saved && !dirty && (
            <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
              <Check className="size-3.5" />
              Opgeslagen
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="ml-auto text-destructive"
            title="Vergadering verwijderen"
            disabled={isPending}
            onClick={remove}
          >
            <Trash2 />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

type SaveState = "idle" | "saving" | "saved" | "error";

function TextCard({
  meetingId,
  agenda,
  notes,
}: {
  meetingId: string;
  agenda: string;
  notes: string;
}) {
  const [text, setText] = useState({ agenda, notes });
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [lastSaved, setLastSaved] = useState({ agenda, notes });
  const dirty = text.agenda !== lastSaved.agenda || text.notes !== lastSaved.notes;

  useEffect(() => {
    if (!dirty) return;
    const timer = setTimeout(async () => {
      setSaveState("saving");
      try {
        await saveMeetingTextAction(meetingId, text);
        setLastSaved(text);
        setSaveState("saved");
      } catch {
        setSaveState("error");
      }
    }, 1200);
    return () => clearTimeout(timer);
  }, [text, dirty, meetingId]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  return (
    <Card className="border-border/60">
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle className="text-base">Agenda &amp; notulen</CardTitle>
        <span className="text-xs text-muted-foreground" aria-live="polite">
          {saveState === "saving" && "Opslaan…"}
          {saveState === "saved" && !dirty && "Automatisch opgeslagen"}
          {saveState === "error" && <span className="text-destructive">Opslaan mislukt</span>}
          {dirty && saveState !== "saving" && saveState !== "error" && "Niet-opgeslagen wijzigingen"}
        </span>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="m-agenda">Agenda</Label>
          <Textarea
            id="m-agenda"
            value={text.agenda}
            onChange={(e) => setText((prev) => ({ ...prev, agenda: e.target.value }))}
            placeholder={"1. Opening\n2. Terugblik\n3. Taken doorlopen\n4. Rondvraag"}
            className="min-h-24"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="m-notes">Notulen</Label>
          <Textarea
            id="m-notes"
            value={text.notes}
            onChange={(e) => setText((prev) => ({ ...prev, notes: e.target.value }))}
            placeholder="Wat is er besproken? Schrijf het hier op — alles is later terug te zoeken."
            className="min-h-72"
          />
        </div>
      </CardContent>
    </Card>
  );
}

function DecisionsCard({
  meetingId,
  decisions,
}: {
  meetingId: string;
  decisions: DecisionDTO[];
}) {
  const [text, setText] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState("");
  const [isPending, startTransition] = useTransition();

  function add() {
    const value = text.trim();
    if (!value) return;
    startTransition(async () => {
      await addDecisionAction(meetingId, value);
      setText("");
    });
  }

  function saveEdit(id: string) {
    startTransition(async () => {
      await updateDecisionAction(id, editText);
      setEditingId(null);
    });
  }

  return (
    <Card className="border-border/60">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Gavel className="size-4 text-primary" />
          Besluiten
          <span className="text-sm font-normal text-muted-foreground">({decisions.length})</span>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {decisions.length > 0 && (
          <ol className="flex flex-col divide-y divide-border/60 rounded-lg border border-border/60">
            {decisions.map((decision, index) => (
              <li
                key={decision.id}
                id={`besluit-${decision.id}`}
                className="flex items-start gap-3 px-3 py-2.5 target:bg-amber-50 dark:target:bg-amber-500/10"
              >
                <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
                  {index + 1}
                </span>
                {editingId === decision.id ? (
                  <div className="flex min-w-0 flex-1 flex-col gap-2">
                    <Textarea
                      value={editText}
                      autoFocus
                      onChange={(e) => setEditText(e.target.value)}
                      className="min-h-16"
                    />
                    <div className="flex gap-2">
                      <Button type="button" size="xs" disabled={isPending} onClick={() => saveEdit(decision.id)}>
                        Opslaan
                      </Button>
                      <Button type="button" size="xs" variant="ghost" onClick={() => setEditingId(null)}>
                        <X />
                        Annuleren
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="min-w-0 flex-1 text-sm whitespace-pre-wrap">{decision.text}</p>
                    <div className="flex shrink-0 gap-0.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        title="Bewerken"
                        onClick={() => {
                          setEditingId(decision.id);
                          setEditText(decision.text);
                        }}
                      >
                        <Pencil />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        title="Verwijderen"
                        disabled={isPending}
                        onClick={() => startTransition(() => deleteDecisionAction(decision.id))}
                      >
                        <Trash2 className="text-destructive" />
                      </Button>
                    </div>
                  </>
                )}
              </li>
            ))}
          </ol>
        )}
        <div className="flex gap-2">
          <Input
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") add();
            }}
            placeholder="Besluit toevoegen… (Enter)"
          />
          <Button type="button" disabled={isPending || !text.trim()} onClick={add}>
            <Plus />
            Toevoegen
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function AttendeesCard({
  meetingId,
  members,
  presentMemberIds,
}: {
  meetingId: string;
  members: MemberDTO[];
  presentMemberIds: string[];
}) {
  const [present, setPresent] = useState(new Set(presentMemberIds));
  const [, startTransition] = useTransition();

  function toggle(memberId: string, value: boolean) {
    setPresent((prev) => {
      const next = new Set(prev);
      if (value) next.add(memberId);
      else next.delete(memberId);
      return next;
    });
    startTransition(() => setAttendeeAction(meetingId, memberId, value));
  }

  return (
    <Card className="border-border/60">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Users className="size-4 text-primary" />
          Aanwezig
          <span className="text-sm font-normal text-muted-foreground">
            ({present.size}/{members.length})
          </span>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-1.5 sm:grid-cols-2">
        {members.map((member) => (
          <label
            key={member.id}
            className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-muted/50"
          >
            <Checkbox
              checked={present.has(member.id)}
              onCheckedChange={(value) => toggle(member.id, value === true)}
            />
            <MemberAvatar name={member.name} />
            <span className="truncate">{member.name}</span>
          </label>
        ))}
      </CardContent>
    </Card>
  );
}
