import type { Message } from '@/types';

/**
 * Extract the real spend for a single message from its provider metadata.
 * - BYOK: upstream charge paid directly via the user's key (OR's `cost` is 0).
 *   Falls back to `cost` if `cost_details` is unexpectedly missing.
 * - Non-BYOK: OR's `cost` is the post-discount amount paid to OR.
 */
export function getMessageCost(metadata: any): number | null {
    if (!metadata) return null;
    const raw = metadata.is_byok === true
        ? (metadata.cost_details?.upstream_inference_cost ?? metadata.cost)
        : metadata.cost;
    return typeof raw === 'number' ? raw : null;
}

/**
 * Sum the recorded cost across a list of messages (BYOK and non-BYOK equally).
 */
export function sumMessageCosts(messages: Message[]): number {
    let total = 0;
    for (const msg of messages) {
        const cost = getMessageCost(msg.metadata);
        if (cost !== null) total += cost;
    }
    return total;
}