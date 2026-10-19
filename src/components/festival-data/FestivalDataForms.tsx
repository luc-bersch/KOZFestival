"use client";

import { useState, useTransition } from "react";
import { Building2, Check, Loader2, MapPin } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  profileLabels,
  yearDetailLabels,
  type FestivalProfile,
  type YearDetails,
} from "@/lib/festival-data/types";
import { saveFestivalProfileAction } from "@/app/(app)/festivals/[festivalId]/actions";
import { saveYearDetailsAction } from "@/app/(app)/festivals/[festivalId]/[year]/actions";

function useSaver<T>(initial: T, save: (value: T) => Promise<void>) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState<T>(initial);
  const [isPending, startTransition] = useTransition();
  const [justSaved, setJustSaved] = useState(false);
  const dirty = JSON.stringify(value) !== JSON.stringify(saved);

  return {
    value,
    dirty,
    isPending,
    justSaved: justSaved && !dirty,
    update<K extends keyof T>(key: K, next: T[K]) {
      setJustSaved(false);
      setValue((prev) => ({ ...prev, [key]: next }));
    },
    submit() {
      startTransition(async () => {
        await save(value);
        setSaved(value);
        setJustSaved(true);
      });
    },
  };
}

function SaveBar({
  dirty,
  isPending,
  justSaved,
  onSave,
}: {
  dirty: boolean;
  isPending: boolean;
  justSaved: boolean;
  onSave: () => void;
}) {
  return (
    <div className="flex items-center gap-3 pt-1">
      <Button type="button" disabled={!dirty || isPending} onClick={onSave}>
        {isPending && <Loader2 className="animate-spin" />}
        Opslaan
      </Button>
      {justSaved && (
        <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
          <Check className="size-3.5" />
          Opgeslagen
        </span>
      )}
    </div>
  );
}

export function FestivalDataForms({
  festivalId,
  festivalYearId,
  year,
  initialProfile,
  initialDetails,
}: {
  festivalId: string;
  festivalYearId: string;
  year: number;
  initialProfile: FestivalProfile;
  initialDetails: YearDetails;
}) {
  const profile = useSaver(initialProfile, (value) => saveFestivalProfileAction(festivalId, value));
  const details = useSaver(initialDetails, (value) => saveYearDetailsAction(festivalYearId, value));

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card className="border-border/60">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Building2 className="size-4 text-primary" />
            Organisator
          </CardTitle>
          <CardDescription>Dezelfde gegevens elk jaar — handig voor alle aanvraagformulieren.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {(Object.keys(profileLabels) as (keyof FestivalProfile)[]).map((key) => (
            <div key={key} className="flex flex-col gap-1.5">
              <Label htmlFor={`profile-${key}`}>{profileLabels[key]}</Label>
              <Input
                id={`profile-${key}`}
                value={profile.value[key]}
                onChange={(e) => profile.update(key, e.target.value)}
              />
            </div>
          ))}
          <SaveBar
            dirty={profile.dirty}
            isPending={profile.isPending}
            justSaved={profile.justSaved}
            onSave={profile.submit}
          />
        </CardContent>
      </Card>

      <Card className="border-border/60">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <MapPin className="size-4 text-primary" />
            Editie {year}
          </CardTitle>
          <CardDescription>Locatie en omvang van deze editie.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {(Object.keys(yearDetailLabels) as (keyof YearDetails)[]).map((key) => (
            <div key={key} className="flex flex-col gap-1.5">
              <Label htmlFor={`details-${key}`}>{yearDetailLabels[key]}</Label>
              {key === "description" ? (
                <Textarea
                  id={`details-${key}`}
                  value={details.value[key]}
                  onChange={(e) => details.update(key, e.target.value)}
                  placeholder="Soort evenement en doelstellingen, in een paar zinnen"
                  className="min-h-24"
                />
              ) : (
                <Input
                  id={`details-${key}`}
                  value={details.value[key]}
                  onChange={(e) => details.update(key, e.target.value)}
                />
              )}
            </div>
          ))}
          <SaveBar
            dirty={details.dirty}
            isPending={details.isPending}
            justSaved={details.justSaved}
            onSave={details.submit}
          />
        </CardContent>
      </Card>
    </div>
  );
}
