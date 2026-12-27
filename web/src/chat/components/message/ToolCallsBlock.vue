<template>
    <div class="tool-calls-block">
        <details v-for="tc in toolCalls" :key="tc.id" class="tool-call-item">
            <summary>
                <div class="summary-left">
                    <svg class="tool-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.wrench"></svg>
                    <span class="tool-name">{{ tc.function.name }}</span>
                    <span v-if="getArgsPreview(tc.function.arguments)" class="args-preview">
                        {{ getArgsPreview(tc.function.arguments) }}
                    </span>
                </div>
                <svg class="chevron-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.chevron_right"></svg>
            </summary>
            <div class="tool-call-body">
                <pre class="tool-args">{{ formatArguments(tc.function.arguments) }}</pre>
                <div class="tool-call-id">ID: {{ tc.id }}</div>
            </div>
        </details>
    </div>
</template>

<script setup lang="ts">
import { ToolCall } from '@/types';
import { ICONS } from '@/icons';

defineProps<{
    toolCalls: ToolCall[];
}>();

function getArgsPreview(raw: string): string {
    if (!raw || !raw.trim()) return '';
    try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            for (const key of ['query', 'url', 'command', 'path']) {
                if (typeof parsed[key] === 'string' && parsed[key].trim()) {
                    return parsed[key].trim();
                }
            }
            const firstVal = Object.values(parsed).find(v => typeof v === 'string' && v.trim());
            if (typeof firstVal === 'string') return firstVal.trim();
        }
    } catch {
        // Fall through to raw preview
    }
    return raw.trim();
}

function formatArguments(raw: string): string {
    if (!raw || !raw.trim()) return '{}';
    try {
        return JSON.stringify(JSON.parse(raw), null, 2);
    } catch {
        return raw;
    }
}
</script>

<style scoped>
.tool-calls-block {
    margin-top: 10px;
    display: flex;
    flex-direction: column;
    gap: 6px;
}

.tool-call-item summary {
    cursor: pointer;
    color: var(--text-muted);
    font-size: 13px;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 4px 0;
    user-select: none;
    list-style: none;
}

.tool-call-item summary::-webkit-details-marker {
    display: none;
}

.tool-call-item summary:hover {
    color: var(--text-secondary);
}

.summary-left {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
}

.tool-icon {
    color: var(--accent-blue);
    flex-shrink: 0;
}

.tool-name {
    font-family: monospace;
    font-weight: 600;
    color: var(--text-secondary);
    flex-shrink: 0;
}

.args-preview {
    color: var(--text-faded);
    font-family: monospace;
    font-size: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.chevron-icon {
    color: var(--text-faded);
    transition: transform 0.2s ease;
    flex-shrink: 0;
}

.tool-call-item[open] .chevron-icon {
    transform: rotate(90deg);
}

.tool-call-body {
    margin-top: 6px;
    border-left: 2px solid var(--border-default);
    padding-left: 14px;
    padding-top: 4px;
    padding-bottom: 4px;
}

.tool-args {
    margin: 0;
    padding: 8px 10px;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-sm);
    font-family: monospace;
    font-size: 12px;
    line-height: 1.5;
    color: var(--text-secondary);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 240px;
    overflow-y: auto;
}

.tool-call-id {
    margin-top: 4px;
    font-family: monospace;
    font-size: 11px;
    color: var(--text-faded);
}
</style>
