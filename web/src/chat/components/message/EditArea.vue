<template>
    <div class="edit-area">
        <div
            class="edit-container"
            :class="{ 'drag-over': isDragOver }"
            @dragenter="onDragEnter"
            @dragover="onDragOver"
            @dragleave="onDragLeave"
            @drop="onDrop"
        >
            <AttachmentDraftList
                v-if="isUser"
                :drafts="drafts"
                @remove-draft="emit('remove-draft', $event)"
                @retry-draft="emit('retry-draft', $event)"
            />
            <textarea 
                ref="textareaRef"
                class="edit-textarea" 
                :value="editingText" 
                @input="handleInput"
                @paste="handlePaste"
            ></textarea>
        </div>
        <div class="edit-actions">
            <button v-if="isUser" :disabled="!canSave" @click="emit('save-edit', true)" class="btn-primary">Save & Send</button>
            <button :disabled="!canSave" @click="emit('save-edit', false)" class="btn-secondary">Save</button>
            <button @click="emit('cancel-edit')" class="btn-ghost">Cancel</button>
            <template v-if="isUser">
                <button @click="fileInputRef?.click()" class="btn-secondary attach-btn" title="Attach files">
                    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.paperclip"></svg>
                    <span>Attach</span>
                </button>
                <input
                    ref="fileInputRef"
                    type="file"
                    multiple
                    accept="image/png,image/jpeg,image/webp,image/gif,application/pdf"
                    class="hidden-file-input"
                    @change="onFilesChosen"
                />
            </template>
        </div>
    </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import AttachmentDraftList from '../attachments/AttachmentDraftList.vue';
import { useAutoResizeTextarea } from '@/chat/composables/useAutoResizeTextarea';
import { AttachmentDraft } from '@/types';
import { ICONS } from '@/icons';

const props = defineProps<{ 
    editingText: string,
    role: string,
    drafts: AttachmentDraft[]
}>();

const emit = defineEmits<{
    (e: 'update:editingText', value: string): void,
    (e: 'save-edit', shouldGenerate: boolean): void,
    (e: 'cancel-edit'): void,
    (e: 'files-added', files: File[]): void,
    (e: 'remove-draft', localId: string): void,
    (e: 'retry-draft', localId: string): void
}>();

const isUser = computed(() => props.role === 'user');
const hasReadyAttachment = computed(() => props.drafts.some(d => d.status === 'done'));
const hasBlockingDrafts = computed(() => props.drafts.some(d => d.status === 'uploading' || d.status === 'error'));
const canSave = computed(() => {
    const hasText = props.editingText.trim().length > 0;
    if (!isUser.value) return hasText;
    return (hasText || hasReadyAttachment.value) && !hasBlockingDrafts.value;
});

const fileInputRef = ref<HTMLInputElement | null>(null);
const isDragOver = ref(false);
let dragDepth = 0;

// Use composable, passing a getter for the editingText
const { textareaRef, adjustHeight } = useAutoResizeTextarea(() => props.editingText);

function handleInput(event: Event) {
    const target = event.target as HTMLTextAreaElement;
    emit('update:editingText', target.value);
    adjustHeight();
}

// --- File intake (user role only): picker, drag & drop, paste ---

function onFilesChosen(event: Event) {
    const input = event.target as HTMLInputElement;
    if (input.files?.length) emit('files-added', Array.from(input.files));
    input.value = ''; // Allow re-choosing the same file
}

function onDragEnter(event: DragEvent) {
    if (!isUser.value) return;
    event.preventDefault();
    dragDepth++;
    isDragOver.value = true;
}

function onDragOver(event: DragEvent) {
    if (!isUser.value) return;
    event.preventDefault();
}

function onDragLeave() {
    if (!isUser.value) return;
    dragDepth--;
    if (dragDepth <= 0) {
        dragDepth = 0;
        isDragOver.value = false;
    }
}

function onDrop(event: DragEvent) {
    if (!isUser.value) return;
    event.preventDefault();
    dragDepth = 0;
    isDragOver.value = false;
    const files = Array.from(event.dataTransfer?.files ?? []);
    if (files.length) emit('files-added', files);
}

function handlePaste(event: ClipboardEvent) {
    if (!isUser.value) return;
    const files = Array.from(event.clipboardData?.files ?? []);
    if (files.length) {
        event.preventDefault(); // Files found in the clipboard: attach instead of pasting as text
        emit('files-added', files);
    }
}
</script>

<style scoped>
.edit-area {
    margin-top: 8px;
}

.edit-container {
    display: flex;
    flex-direction: column;
    gap: 8px;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-md);
    padding: 12px;
    transition: border-color 0.2s, box-shadow 0.2s;
}

.edit-container:focus-within,
.edit-container.drag-over {
    border-color: var(--accent-blue);
    box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.2);
}

.edit-textarea {
    width: 100%;
    min-height: 100px;
    max-height: 300px;
    background: transparent;
    border: none;
    color: var(--text-primary);
    padding: 0;
    font-family: inherit;
    font-size: 15px;
    line-height: 1.6;
    box-sizing: border-box;
    resize: none; /* Disable manual resize, we handle it automatically */
    overflow-y: auto; /* Scroll when exceeding max-height */
    outline: none;
}

.edit-actions {
    margin-top: 8px;
    display: flex;
    align-items: center;
    gap: 8px;
    justify-content: flex-start;
}

.attach-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
}

.hidden-file-input {
    display: none;
}
</style>
