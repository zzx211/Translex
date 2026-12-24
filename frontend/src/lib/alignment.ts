import type { AlignmentItem } from "../types";

/**
 * Compute all alignment groups linked to the clicked sentence IDs by ID-based
 * bipartite connectivity (supports 1:N splits, N:1 merges and chains).
 * Never uses array index position.
 */
export function computeLinkedGroupIds(items: AlignmentItem[], clickedSentenceIds: string[]): string[] {
  if (!clickedSentenceIds.length || !items.length) return [];
  const sentenceToGroups = new Map<string, Set<string>>();
  const groupById = new Map<string, AlignmentItem>();
  const groupToSentences = new Map<string, Set<string>>();

  for (const g of items) {
    groupById.set(g.id, g);
    groupToSentences.set(g.id, new Set(g.sentence_ids));
    for (const sid of g.sentence_ids) {
      if (!sentenceToGroups.has(sid)) sentenceToGroups.set(sid, new Set());
      sentenceToGroups.get(sid)!.add(g.id);
    }
  }

  const visitedSentences = new Set<string>();
  const visitedGroups = new Set<string>();
  const queueS = [...clickedSentenceIds];

  while (queueS.length) {
    const sid = queueS.shift()!;
    if (visitedSentences.has(sid)) continue;
    visitedSentences.add(sid);
    const gids = sentenceToGroups.get(sid);
    if (!gids) continue;
    for (const gid of gids) {
      if (visitedGroups.has(gid)) continue;
      visitedGroups.add(gid);
      const sids = groupToSentences.get(gid);
      if (sids) {
        for (const nsid of sids) {
          if (!visitedSentences.has(nsid)) queueS.push(nsid);
        }
      }
    }
  }

  // Preserve display order only for deterministic return order; membership is purely ID-based.
  return items.filter((g) => visitedGroups.has(g.id)).map((g) => g.id);
}

export function findItemBySentenceId(items: AlignmentItem[], sentenceId: string): AlignmentItem | undefined {
  return items.find((it) => it.sentence_ids.includes(sentenceId));
}

export function sentenceIdsOfGroups(items: AlignmentItem[], groupIds: string[]): string[] {
  const set = new Set<string>();
  for (const gid of groupIds) {
    const g = items.find((it) => it.id === gid);
    if (g) g.sentence_ids.forEach((s) => set.add(s));
  }
  return Array.from(set);
}
