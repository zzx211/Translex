import { describe, expect, it } from "vitest";
import { computeLinkedGroupIds, findItemBySentenceId } from "../lib/alignment";
import type { AlignmentItem } from "../types";

function makeGroup(id: string, sentenceIds: string[], text: string): AlignmentItem {
  return {
    id,
    sentence_ids: sentenceIds,
    page_number: 1,
    paragraph_id: "p1",
    kind: "paragraph",
    source_text: `src-${sentenceIds.join("+")}`,
    source_parts: sentenceIds.map((s) => ({ sentence_id: s, text: `src-${s}`, source_page: 1 })),
    translation: text,
    machine_translation: text,
    custom_translation: null,
    is_group: sentenceIds.length > 1,
    is_split: false,
    is_manually_edited: false,
    translation_status: "completed",
    revision: 1,
    warning: null,
    updated_at: "2026-01-01",
  };
}

describe("ID-based bilingual alignment (never array index)", () => {
  it("links 1:1 by sentence_id even when array order differs", () => {
    const items = [
      makeGroup("g2", ["s2"], "二"),
      makeGroup("g3", ["s3"], "三"),
      makeGroup("g1", ["s1"], "一"),
    ];
    const linked = computeLinkedGroupIds(items, ["s1"]);
    expect(linked).toEqual(["g1"]);
    expect(findItemBySentenceId(items, "s1")?.translation).toBe("一");
  });

  it("supports 1:N split mapping and N:1 merged mapping via shared IDs", () => {
    const gSplitA = { ...makeGroup("gSplitA", ["s1"], "片段一"), is_split: true };
    const gSplitB = { ...makeGroup("gSplitB", ["s1"], "片段二"), is_split: true };
    const gMerge = { ...makeGroup("gMerge", ["s2", "s3"], "合并译文"), is_group: true };
    const gOther = makeGroup("gOther", ["s4"], "无关句");

    const items = [gOther, gMerge, gSplitB, gSplitA];

    // Clicking source s1 highlights BOTH split parts, not unrelated items.
    expect(new Set(computeLinkedGroupIds(items, ["s1"]))).toEqual(new Set(["gSplitA", "gSplitB"]));

    // Clicking one split target segment highlights source group too via shared ID.
    expect(new Set(computeLinkedGroupIds(items, ["s1"]))).toContain("gSplitA");

    // Clicking merged group's first sentence highlights merged group containing s2 & s3.
    expect(computeLinkedGroupIds(items, ["s2"])).toEqual(["gMerge"]);
    // Clicking s3 also resolves the exact same merged group by ID, not position.
    expect(computeLinkedGroupIds(items, ["s3"])).toEqual(["gMerge"]);
  });

  it("handles chained many-to-many mappings transitively", () => {
    const a = makeGroup("gA", ["s1", "s2"], "A");
    const b = makeGroup("gB", ["s2", "s3"], "B");
    const c = makeGroup("gC", ["s4"], "C");
    const linked = computeLinkedGroupIds([c, b, a], ["s1"]);
    expect(new Set(linked)).toEqual(new Set(["gA", "gB"]));
  });
});
