import { Check, Copy, FolderPlus } from "lucide-react";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { SyncLevels } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { shareLines, shareNameProblem, type ShareLine } from "@/lib/shareLines";

interface NewShareCardProps {
  levels: SyncLevels;
  names: { source: string; target: string };
}

type CopyState = "idle" | "copied" | "failed";

function CopyLine({ item, present }: { item: ShareLine; present: boolean | null }) {
  const { t } = useTranslation();
  const [state, setState] = useState<CopyState>("idle");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(item.line);
      setState("copied");
    } catch {
      // Ohne Zugriff auf die Zwischenablage bleibt das Markieren von Hand.
      setState("failed");
    }
  };
  return (
    <div className="flex flex-col gap-1">
      <p className="text-xs text-muted-foreground">
        {t("settings.newShare.file", { file: item.file })}
        {present === true && (
          <span data-testid="new-share-present"> · {t("settings.newShare.present")}</span>
        )}
      </p>
      <div className="flex items-center gap-2">
        <code className="grow overflow-x-auto rounded bg-muted px-2 py-1 font-mono text-sm whitespace-pre">
          {item.line}
        </code>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void copy()}
          aria-label={t("settings.newShare.copyLabel", { file: item.file })}
        >
          {state === "copied" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          {state === "copied" ? t("settings.newShare.copied") : t("settings.newShare.copy")}
        </Button>
      </div>
      {state === "failed" && (
        <p className="text-xs text-destructive" role="alert">
          {t("settings.newShare.copyFailed")}
        </p>
      )}
    </div>
  );
}

/** Fertige Zeilen für die drei Ebenen einer neuen Share; TwinRaid trägt nichts ein. */
export function NewShareCard({ levels, names }: NewShareCardProps) {
  const { t } = useTranslation();
  const [value, setValue] = useState("");
  const id = useId();
  const name = value.trim();
  const problem = name === "" ? null : shareNameProblem(name, levels.configured);
  const lists = { target: levels.target, source: levels.source, config: levels.configured };
  return (
    <Card data-testid="settings-new-share">
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <FolderPlus className="size-5" aria-hidden="true" />
            {t("settings.newShare.title")}
          </CardTitle>
          <CardDescription>{t("settings.newShare.description")}</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <label htmlFor={id} className="text-sm font-medium">
            {t("settings.newShare.name")}
          </label>
          <Input
            id={id}
            value={value}
            onChange={(event) => {
              setValue(event.target.value);
            }}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-invalid={problem !== null}
          />
          {problem !== null && (
            <p className="text-sm text-destructive" data-testid="new-share-problem">
              {t(`settings.newShare.problems.${problem}`)}
            </p>
          )}
        </div>
        {name !== "" && problem === null && (
          <ol className="flex flex-col gap-4" data-testid="new-share-lines">
            {shareLines(name).map((item, index) => (
              <li key={`${item.level}-${name}`} className="flex flex-col gap-1">
                <p className="text-sm font-medium">
                  {index + 1}. {t(`settings.newShare.steps.${item.level}`, names)}
                </p>
                <CopyLine item={item} present={lists[item.level]?.includes(name) ?? null} />
              </li>
            ))}
          </ol>
        )}
        <p className="text-xs text-muted-foreground">{t("settings.newShare.hint", names)}</p>
      </CardContent>
    </Card>
  );
}
