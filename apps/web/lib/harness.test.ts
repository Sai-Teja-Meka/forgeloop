import { describe, expect, it } from "vitest";

import { activateLabel, formatHarnessValue } from "./harness";

describe("formatHarnessValue", () => {
  it("passes strings through and stringifies scalars", () => {
    expect(formatHarnessValue("ollama")).toBe("ollama");
    expect(formatHarnessValue(0.1)).toBe("0.1");
    expect(formatHarnessValue(false)).toBe("false");
  });

  it("renders empty and missing values as an em dash", () => {
    expect(formatHarnessValue(null)).toBe("—");
    expect(formatHarnessValue(undefined)).toBe("—");
    expect(formatHarnessValue([])).toBe("—");
  });

  it("renders lists as bulleted lines", () => {
    expect(formatHarnessValue(["a", "b"])).toBe("• a\n• b");
  });
});

describe("activateLabel", () => {
  it("says Roll back only for versions older than the active one", () => {
    expect(activateLabel(1, 3)).toBe("Roll back");
    expect(activateLabel(4, 3)).toBe("Activate");
  });
});
