<template>
    <div v-if="drafts.length" class="attachment-drafts">
        <div
            v-for="d in drafts"
            :key="d.localId"
            class="draft-chip"
            :class="{ 'error': d.status === 'error', 'clickable': d.status === 'done' }"
            @click="openDraftPreview(d)"
        >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="draftMime(d) === 'application/pdf' ? ICONS.file_text : ICONS.image"></svg>
            <span class="chip-name" :title="draftName(d)">{{ draftName(d) }}</span>
            <span v-if="d.status === 'uploading'" class="spinner chip-spinner"></span>
            <span v-else-if="d.status === 'error'" class="chip-sub error-text">{{ d.error }}</span>
            <span v-else class="chip-sub">{{ draftMime(d) }} · {{ formatFileSize(draftSize(d)) }}</span>
            <button v-if="d.status === 'error' && d.file" class="chip-btn" title="Retry upload" @click.stop="emit('retry-draft', d.localId)">
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.rotate_cw"></svg>
            </button>
            <button class="chip-btn" title="Remove" @click.stop="emit('remove-draft', d.localId)">
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.x"></svg>
            </button>
        </div>
    </div>
    <AttachmentPreview v-if="previewing" :attachment="previewing" @close="previewing = null" />
</template>

<script setup lang="ts">
import { ref } from 'vue';
import AttachmentPreview from './AttachmentPreview.vue';
import { formatFileSize } from '@/utils/format';
import { AttachmentDraft, AttachmentMeta } from '@/types';
import { ICONS } from '@/icons';

defineProps<{
    drafts: AttachmentDraft[]
}>();

const emit = defineEmits<{
    (e: 'remove-draft', localId: string): void,
    (e: 'retry-draft', localId: string): void
}>();

const previewing = ref<AttachmentMeta | null>(null);

function draftName(d: AttachmentDraft): string {
    return d.meta?.filename ?? d.file?.name ?? 'file';
}

function draftMime(d: AttachmentDraft): string {
    return d.meta?.mime_type ?? d.file?.type ?? '';
}

function draftSize(d: AttachmentDraft): number {
    return d.meta?.size ?? d.file?.size ?? 0;
}

// Only completed drafts have a server blob to preview; uploading/error chips stay inert
function openDraftPreview(draft: AttachmentDraft) {
    if (draft.status === 'done' && draft.meta) previewing.value = draft.meta;
}
</script>

<style scoped>
.attachment-drafts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}

.draft-chip {
    display: flex;
    align-items: center;
    gap: 6px;
    max-width: 260px;
    background: var(--bg-tertiary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-md);
    padding: 4px 8px;
    font-size: 12px;
    color: var(--text-muted);
}

.draft-chip.error {
    border-color: var(--accent-red);
}

.draft-chip.clickable {
    cursor: pointer;
}

.draft-chip.clickable:hover {
    border-color: var(--accent-blue);
}

.chip-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text-primary);
}

.chip-sub {
    color: var(--text-faded);
    white-space: nowrap;
}

.chip-sub.error-text {
    color: var(--accent-red);
}

.chip-spinner {
    width: 12px;
    height: 12px;
}

.chip-btn {
    display: flex;
    align-items: center;
    background: none;
    border: none;
    padding: 0;
    cursor: pointer;
    color: var(--text-muted);
}

.chip-btn:hover {
    color: var(--text-primary);
}
</style>
