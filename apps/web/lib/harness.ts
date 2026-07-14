/** Render one harness value (scalar, list, or object) for config and diff cells. */
export function formatHarnessValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    if (value.length === 0) return "—";
    return value.map((item) => `• ${formatHarnessValue(item)}`).join("\n");
  }
  if (typeof value === "object") return JSON.stringify(value, null, 2);
  return String(value);
}

/** The button label for pointing the active-version pointer at `version`. */
export function activateLabel(version: number, activeVersion: number): string {
  return version < activeVersion ? "Roll back" : "Activate";
}
