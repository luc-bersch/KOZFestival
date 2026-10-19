"use client";

import { useState, useTransition } from "react";
import { Crown, Loader2, Mail, Plus, Trash2, UserCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { MemberAvatar } from "@/components/common/MemberAvatar";
import type { MemberDTO } from "@/lib/tasks/dto";
import {
  addMemberAction,
  removeMemberAction,
} from "@/app/(app)/festivals/[festivalId]/instellingen/actions";

export function TeamSettings({
  festivalId,
  members,
  isOwner,
}: {
  festivalId: string;
  members: MemberDTO[];
  isOwner: boolean;
}) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function add() {
    if (!name.trim()) {
      setError("Vul een naam in.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await addMemberAction(festivalId, { name, email });
      if ("error" in result) {
        setError(result.error);
        return;
      }
      setName("");
      setEmail("");
    });
  }

  function remove(member: MemberDTO) {
    if (!window.confirm(`${member.name} uit het team verwijderen? Toegewezen taken worden niet-toegewezen.`)) {
      return;
    }
    startTransition(async () => {
      const result = await removeMemberAction(member.id);
      if ("error" in result) setError(result.error);
    });
  }

  return (
    <Card className="border-border/60">
      <CardHeader>
        <CardTitle className="text-base">Team</CardTitle>
        <CardDescription>
          Teamleden kunnen taken krijgen en worden bij vergaderingen als aanwezig aangevinkt. Met een
          e-mailadres krijgen ze ook toegang: zodra iemand zich met dat adres registreert, ziet die het
          festival.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ul className="flex flex-col divide-y divide-border/60 rounded-lg border border-border/60">
          {members.map((member) => (
            <li key={member.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
              <MemberAvatar name={member.name} className="size-8 text-xs" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{member.name}</p>
                {member.email && (
                  <p className="flex items-center gap-1 truncate text-xs text-muted-foreground">
                    <Mail className="size-3" />
                    {member.email}
                  </p>
                )}
              </div>
              {member.role === "owner" ? (
                <Badge variant="secondary" className="gap-1">
                  <Crown />
                  Eigenaar
                </Badge>
              ) : member.hasAccount ? (
                <Badge variant="outline" className="gap-1 text-emerald-700 dark:text-emerald-400">
                  <UserCheck />
                  Heeft toegang
                </Badge>
              ) : member.email ? (
                <Badge variant="outline">Wacht op registratie</Badge>
              ) : (
                <Badge variant="outline">Geen account</Badge>
              )}
              {isOwner && member.role !== "owner" && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  title="Verwijderen"
                  disabled={isPending}
                  onClick={() => remove(member)}
                >
                  <Trash2 className="text-destructive" />
                </Button>
              )}
            </li>
          ))}
        </ul>

        {isOwner ? (
          <div className="flex flex-wrap items-center gap-2">
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Naam"
              className="min-w-40 flex-1"
              aria-label="Naam"
            />
            <Input
              value={email}
              type="email"
              onChange={(e) => setEmail(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") add();
              }}
              placeholder="E-mailadres (optioneel)"
              className="min-w-52 flex-1"
              aria-label="E-mailadres"
            />
            <Button type="button" disabled={isPending} onClick={add}>
              {isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              Toevoegen
            </Button>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Alleen de eigenaar kan teamleden toevoegen of verwijderen.</p>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
