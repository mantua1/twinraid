// Einrichtungshilfe für eine neue Share (Konzept 10.3, ab v1.0.0): Zeilen für die drei Dateien.
// Nur Anzeige im Browser; der Name geht nie an TwinRaid (CLAUDE.md, Regel 2).

// Wie backend/src/twinraid/config/validators.py; ein Test im Backend vergleicht beides.
export const SHARE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
export const FORBIDDEN_SHARES = ["domains", "system"] as const;

export type ShareNameProblem = "invalid" | "forbidden" | "duplicate";

export function shareNameProblem(
  name: string,
  configured: readonly string[],
): ShareNameProblem | null {
  if (!SHARE_NAME.test(name)) {
    return "invalid";
  }
  const folded = name.toLowerCase();
  if (FORBIDDEN_SHARES.some((item) => item === folded)) {
    return "forbidden";
  }
  // Gleicher Name in anderer Schreibweise: TwinRaid lehnt beide zusammen ab.
  if (configured.some((item) => item !== name && item.toLowerCase() === folded)) {
    return "duplicate";
  }
  return null;
}

export interface ShareLine {
  level: "target" | "source" | "config";
  file: string;
  line: string;
}

/** In der Reihenfolge der Anleitung: erst Groß, dann Klein, dann twinraid.yaml. */
export function shareLines(name: string): ShareLine[] {
  return [
    { level: "target", file: "/boot/config/twinraid/mirror.conf", line: `mirror ${name}` },
    { level: "source", file: "/boot/config/twinraid/source-guard.conf", line: `dataset ${name}` },
    { level: "config", file: "twinraid.yaml", line: `    - ${name}` },
  ];
}
