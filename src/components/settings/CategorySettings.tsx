"use client";

import { useState, useTransition } from "react";
import { Loader2, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { CATEGORY_COLORS, categoryColorClass, type CategoryColor } from "@/lib/tasks/constants";
import type { CategoryDTO } from "@/lib/tasks/dto";
import { cn } from "@/lib/utils";
import {
  addCategoryAction,
  deleteCategoryAction,
  updateCategoryAction,
} from "@/app/(app)/festivals/[festivalId]/instellingen/actions";

const COLOR_KEYS = Object.keys(CATEGORY_COLORS) as CategoryColor[];

function ColorPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (color: CategoryColor) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1">
      {COLOR_KEYS.map((color) => (
        <button
          key={color}
          type="button"
          aria-label={color}
          onClick={() => onChange(color)}
          className={cn(
            "size-5 rounded-full ring-offset-2 ring-offset-background transition",
            categoryColorClass(color),
            value === color ? "ring-2 ring-foreground/60" : "opacity-70 hover:opacity-100"
          )}
        />
      ))}
    </div>
  );
}

function CategoryRow({ category }: { category: CategoryDTO }) {
  const [name, setName] = useState(category.name);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function save(next: { name?: string; color?: string }) {
    setError(null);
    startTransition(async () => {
      const result = await updateCategoryAction(category.id, {
        name: next.name ?? name,
        color: next.color ?? category.color,
      });
      if ("error" in result) {
        setError(result.error);
        setName(category.name);
      }
    });
  }

  return (
    <li className="flex flex-wrap items-center gap-3 px-3 py-2">
      <Input
        value={name}
        disabled={isPending}
        onChange={(e) => setName(e.target.value)}
        onBlur={() => {
          if (name.trim() && name !== category.name) save({ name });
          else setName(category.name);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
        className={cn("h-7 max-w-64 flex-1 border-transparent font-medium", categoryColorClass(category.color))}
        aria-label="Naam categorie"
      />
      <ColorPicker value={category.color} onChange={(color) => save({ color })} />
      {error && <span className="text-xs text-destructive">{error}</span>}
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className="ml-auto"
        title="Verwijderen"
        disabled={isPending}
        onClick={() => {
          if (window.confirm(`Categorie “${category.name}” verwijderen? Taken blijven bestaan, zonder categorie.`)) {
            startTransition(async () => {
              await deleteCategoryAction(category.id);
            });
          }
        }}
      >
        <Trash2 className="text-destructive" />
      </Button>
    </li>
  );
}

export function CategorySettings({
  festivalId,
  categories,
}: {
  festivalId: string;
  categories: CategoryDTO[];
}) {
  const [name, setName] = useState("");
  const [color, setColor] = useState<CategoryColor>("sky");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function add() {
    if (!name.trim()) return;
    setError(null);
    startTransition(async () => {
      const result = await addCategoryAction(festivalId, { name, color });
      if ("error" in result) setError(result.error);
      else setName("");
    });
  }

  return (
    <Card className="border-border/60">
      <CardHeader>
        <CardTitle className="text-base">Taakcategorieën</CardTitle>
        <CardDescription>
          Taken kunnen aan een categorie (een werkgroep of onderwerp) en/of aan een persoon gekoppeld worden.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ul className="flex flex-col divide-y divide-border/60 rounded-lg border border-border/60">
          {categories.map((category) => (
            <CategoryRow key={`${category.id}-${category.name}-${category.color}`} category={category} />
          ))}
        </ul>
        <div className="flex flex-wrap items-center gap-3">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") add();
            }}
            placeholder="Nieuwe categorie"
            className="max-w-64 flex-1"
          />
          <ColorPicker value={color} onChange={setColor} />
          <Button type="button" disabled={isPending || !name.trim()} onClick={add}>
            {isPending ? <Loader2 className="animate-spin" /> : <Plus />}
            Toevoegen
          </Button>
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
