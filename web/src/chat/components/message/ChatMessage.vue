<template>
    <div 
        class="message-tile" 
        :class="{ 
            'is-prompt': isCompact, 
            'is-tool': isTool,
            'user-role': !isCompact && message.role === 'user', 
            'assistant-role': !isCompact && message.role === 'assistant', 
            'error': !isCompact && message.status === 'error' 
        }"
    >
        <!-- Avatar (Only for standard messages) -->
        <div v-if="!isCompact" class="avatar">
            <svg v-if="message.role === 'user'" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.user"></svg>
            <svg v-else viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.bot"></svg>
        </div>
        
        <div class="message-body">
            <!-- Header -->
            <div 
                class="message-header" 
                :class="{ 'prompt-header': isCompact, 'editing': isEditing }"
                @click="isCompact && !isEditing ? toggleExpand() : null"
            >
                <template v-if="isPrompt">
                    <div class="prompt-label">
                        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="message.role === 'system' ? ICONS.settings : ICONS.terminal"></svg>
                        <span>{{ message.role === 'system' ? 'System Prompt' : 'Developer Prompt' }}</span>
                        <svg class="chevron" :class="{ 'expanded': isExpanded || isEditing }" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.chevron_right"></svg>
                    </div>
                    <span v-if="isExpanded" class="msg-time" :title="formatAbsoluteTime(message.created_at)">{{ formatRelativeTime(message.created_at) }}</span>
                </template>
                <template v-else-if="isTool">
                    <div class="prompt-label">
                        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.wrench"></svg>
                        <span class="tool-header-name">{{ message.creation_data?.tool_name || 'Tool' }}</span>
                        <span v-if="message.status === 'pending' || message.status === 'streaming'" class="tool-status">
                            <span class="spinner tool-spinner"></span>
                            Running...
                        </span>
                        <span v-else-if="message.status === 'error'" class="tool-status is-error">Failed</span>
                        <span v-else-if="message.status === 'canceled'" class="tool-status is-muted">Canceled</span>
                        <span v-else-if="toolExecutionTime !== null" class="tool-status is-muted">{{ toolExecutionTime.toFixed(2) }}s</span>
                        <svg class="chevron" :class="{ 'expanded': isExpanded }" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.chevron_right"></svg>
                    </div>
                    <span v-if="isExpanded" class="msg-time" :title="formatAbsoluteTime(message.created_at)">{{ formatRelativeTime(message.created_at) }}</span>
                </template>
                <template v-else>
                    <span class="role-label">{{ message.role === 'user' ? 'User' : 'Assistant' }}</span>
                    <span class="msg-time" :title="formatAbsoluteTime(message.created_at)">{{ formatRelativeTime(message.created_at) }}</span>
                </template>
            </div>
            
            <!-- Content Area -->
            <AttachmentList v-if="!isEditing" :attachments="message.attachments ?? []" />
            <div 
                v-if="!isCompact || isExpanded || isEditing" 
                class="content-wrapper" 
                :class="{ 'prompt-content': isCompact }"
            >
                <EditArea 
                    v-if="isEditing"
                    :editingText="editingText"
                    :role="message.role"
                    :drafts="editingDrafts"
                    @update:editingText="emit('update:editingText', $event)"
                    @save-edit="emit('save-edit', $event)"
                    @cancel-edit="emit('cancel-edit')"
                    @files-added="emit('edit-files-added', $event)"
                    @remove-draft="emit('edit-remove-draft', $event)"
                    @retry-draft="emit('edit-retry-draft', $event)"
                />
                <template v-else>
                    <ReasoningBlock 
                        v-if="!isCompact && message.reasoning" 
                        :reasoning="message.reasoning" 
                        :status="message.status" 
                        :content="message.content"
                    />
                    <div v-if="isTool" class="tool-content">
                        <pre v-if="message.content" class="tool-output">{{ message.content }}</pre>
                        <span v-else-if="message.status === 'pending' || message.status === 'streaming'" class="placeholder">Running tool...</span>
                        <span v-else-if="message.status !== 'error'" class="empty-prompt">Empty output</span>
                    </div>
                    <div v-else class="message-content" :class="{ 'prompt-markdown': isPrompt }">
                        <MdPreview 
                            v-if="message.content"
                            :modelValue="message.content" 
                            theme="dark" 
                            :previewTheme="'github'" 
                            :codeTheme="'github'" 
                            :language="'en-US'"
                            :autoFoldThreshold="Infinity"
                            :class="`markdown-content ${!isPrompt && message.status === 'streaming' && message.content ? 'streaming' : ''}`"
                            @dblclick="handleMarkdownDblClick"
                            @copy="handleMarkdownCopy"
                        />
                        <span v-else-if="!isPrompt && !message.tool_calls?.length && (message.status === 'pending' || message.status === 'streaming')" class="placeholder">Thinking...</span>
                        <span v-else-if="isPrompt" class="empty-prompt">Empty prompt</span>
                    </div>
                    <ToolCallsBlock
                        v-if="message.role === 'assistant' && message.tool_calls?.length"
                        :toolCalls="message.tool_calls"
                    />
                    <ErrorBlock 
                        v-if="!isPrompt && message.status === 'error'" 
                        :errorData="message.error_data" 
                    />
                    <div class="actions-container" ref="actionsContainerRef">
                        <MessageActions 
                            :siblingInfo="siblingInfo" 
                            :isInteractive="isPrompt || message.status === 'complete' || message.status === 'canceled'"
                            :role="message.role"
                            :content="message.content"
                            :source="message.creation_data?.source"
                            :isInspecting="showDetails"
                            :hasToolCalls="Boolean(message.tool_calls?.length)"
                            @switch-sibling="emit('switch-sibling', $event)"
                            @start-edit="emit('start-edit')"
                            @generate="emit('generate')"
                            @inspect="showDetails = !showDetails"
                        />
                        <Transition name="fade">
                            <MessageDetails 
                                v-if="showDetails && (message.role === 'assistant' || message.role === 'tool')" 
                                :creationData="message.creation_data" 
                                :metadata="message.metadata" 
                                :status="message.status"
                                @load-config="emit('load-config')"
                            />
                        </Transition>
                    </div>
                </template>
            </div>
        </div>
    </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onUnmounted } from 'vue';
import { MdPreview } from 'md-editor-v3';
import { Message, AttachmentDraft } from '@/types';
import EditArea from './EditArea.vue';
import ReasoningBlock from './ReasoningBlock.vue';
import MessageActions from './MessageActions.vue';
import MessageDetails from './MessageDetails.vue';
import ErrorBlock from './ErrorBlock.vue';
import AttachmentList from '../attachments/AttachmentList.vue';
import ToolCallsBlock from './ToolCallsBlock.vue';
import { ICONS } from '@/icons';
import { handleMarkdownDblClick, handleMarkdownCopy } from '@/chat/utils/markdownInteractions';
import { formatRelativeTime, formatAbsoluteTime } from '@/utils/time';

const props = defineProps<{ 
    message: Message,
    siblingInfo: { count: number, currentIndex: number },
    isEditing: boolean,
    editingText: string,
    editingDrafts: AttachmentDraft[]
}>();

const emit = defineEmits<{
    (e: 'switch-sibling', direction: 'prev' | 'next'): void,
    (e: 'generate'): void,
    (e: 'start-edit'): void,
    (e: 'cancel-edit'): void,
    (e: 'save-edit', shouldGenerate: boolean): void,
    (e: 'edit-files-added', files: File[]): void,
    (e: 'edit-remove-draft', localId: string): void,
    (e: 'edit-retry-draft', localId: string): void,
    (e: 'update:editingText', value: string): void,
    (e: 'load-config'): void
}>();

const isPrompt = computed(() => props.message.role === 'system' || props.message.role === 'developer');
const isTool = computed(() => props.message.role === 'tool');
const isCompact = computed(() => isPrompt.value || isTool.value);
const toolExecutionTime = computed<number | null>(() => props.message.metadata?.server_metrics?.execution_time ?? null);
const isExpanded = ref(props.siblingInfo.count > 1);
const showDetails = ref(false);

const actionsContainerRef = ref<HTMLElement | null>(null);


function handleClickOutside(event: MouseEvent) {
    if (actionsContainerRef.value && !actionsContainerRef.value.contains(event.target as Node)) {
        showDetails.value = false;
    }
}

// Only listen when the popover is open to save resources
watch(showDetails, (isOpen) => {
    if (isOpen) {
        document.addEventListener('click', handleClickOutside);
    } else {
        document.removeEventListener('click', handleClickOutside);
    }
});

// Clean up listener if the message gets deleted while popover is open
onUnmounted(() => {
    document.removeEventListener('click', handleClickOutside);
});

function toggleExpand() {
    isExpanded.value = !isExpanded.value;
}
</script>

<style scoped>
/* === Base Tile (Shared) === */
.message-tile {
    display: flex;
    gap: 16px;
    padding: 16px 0;
    border-top: 1px solid var(--border-default);
    
    /* Expand into the left margin, then pad the text back to its original spot */
    margin-left: -52px; 
    padding-left: 52px;
}

.message-tile:first-child,
.message-tile.is-prompt:first-child {
    border-top: none;
    margin-top: 0;
}

/* === Standard Message Specifics === */
.avatar {
    width: 32px;
    height: 32px;
    border-radius: var(--radius-md);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    margin-top: 4px;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
}

.user-role .avatar {
    color: var(--accent-blue);
    border-color: var(--accent-blue);
}

.assistant-role .avatar {
    color: var(--accent-green);
    border-color: var(--accent-green);
}

.message-body {
    flex: 1;
    min-width: 0;
}

.actions-container {
    position: relative;
}

/* Floating details fade transition */
.fade-enter-active, .fade-leave-active {
    transition: opacity 0.2s ease, transform 0.2s ease;
}

.fade-enter-from, .fade-leave-to {
    opacity: 0;
    transform: translateY(4px); /* Slight upward/downward slide */
}

/* === Prompt Tile Overrides === */
.message-tile.is-prompt {
    display: block;
    margin: 0; /* Remove margin since we use padding for spacing */
    background: transparent; /* Silent marker: no background */
    border: 1px solid transparent; /* Silent marker: no border */
    border-radius: var(--radius-md);
    overflow: hidden;
    
    /* Add the separator line and spacing just like standard messages */
    border-top: 1px solid var(--border-default);
    padding: 8px 0; 
    
    /* Apply the exact same negative margin and left padding as standard messages */
    margin-left: -52px; 
    padding-left: 52px;
}

.message-header {
    margin-bottom: 8px;
    font-size: 17px;
    font-weight: 600;
    color: var(--text-muted);
    display: flex;
    align-items: baseline;
    gap: 8px;
    user-select: none; /* Prevent text selection on rapid clicks */
}

.message-header.prompt-header {
    cursor: pointer;
    font-size: 14px;
    padding: 6px 0; /* Less padding, remove left padding to align with content */
    margin-bottom: 0; /* Remove inherited margin to eliminate the gap below */
    align-items: center;
    transition: color 0.2s;
    color: var(--text-faded); /* Muted color */
    display: flex;
    gap: 8px; /* Use gap to space out label and time */
}

.message-header.prompt-header:hover {
    color: var(--text-muted);
    background: transparent; /* No background change on hover */
}

.message-header.prompt-header.editing {
    cursor: default;
}

.message-header.prompt-header.editing:hover {
    background: transparent;
    color: var(--text-faded);
}

.chevron {
    transition: transform 0.2s ease;
}

.chevron.expanded {
    transform: rotate(90deg);
}

.prompt-label {
    display: flex;
    align-items: center;
    gap: 8px;
}

.content-wrapper.prompt-content {
    padding: 0 0 12px 48px; /* Remove right padding since there is no border */
    border-top: none; /* Remove border since it's not a block anymore */
    padding-top: 8px;
}

.content-wrapper.prompt-content :deep(.message-footer) {
    opacity: 1;
}

.msg-time {
    font-size: 12px;
    font-weight: 400;
    color: var(--text-faded);
    cursor: default;
    
    /* Hide by default */
    opacity: 0;
    transition: opacity 0.2s ease;
}

/* Show on hover for standard messages */
.message-tile:hover .msg-time {
    opacity: 1;
}

/* Show on hover for prompt headers */
.message-header.prompt-header:hover .msg-time {
    opacity: 1;
}

.user-role .message-header {
    color: var(--accent-blue);
}

.assistant-role .message-header {
    color: var(--accent-green);
}

.message-content {
    font-size: 15px;
    line-height: 1.6;
    color: var(--text-primary);
}

.error .message-content {
    color: #fca5a5; /* Kept hex for specific error tailwind shade */
}

.placeholder {
    color: var(--text-muted);
    font-style: italic;
}

.empty-prompt {
    color: var(--text-faded);
    font-style: italic;
    font-size: 14px;
}

.markdown-content.streaming :deep(.md-editor-preview > p:last-child)::after {
    content: '';
    display: inline-block;
    width: 8px;
    height: 16px;
    background-color: var(--accent-blue);
    margin-left: 4px; /* Increased from 2px to add a space */
    vertical-align: text-bottom;
    animation: blink 1s step-end infinite;
}

.tool-header-name {
    font-family: monospace;
}

.tool-status {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    font-weight: 400;
    color: var(--text-muted);
}

.tool-status.is-error {
    color: #fca5a5;
}

.tool-status.is-muted {
    color: var(--text-faded);
}

.tool-spinner {
    width: 12px;
    height: 12px;
    border-width: 1.5px;
}

.tool-output {
    margin: 0;
    padding: 10px 12px;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-sm);
    font-family: monospace;
    font-size: 13px;
    line-height: 1.5;
    color: var(--text-secondary);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 400px;
    overflow-y: auto;
}

@keyframes blink {
    0%, 100% { opacity: 1; }
    50% { opacity: 0; }
}

/* Responsive: On small screens, remove the negative margin so it doesn't overflow */
@media (max-width: 1024px) {
    .message-tile {
        margin-left: 0;
        padding-left: 0;
    }
}

/* === md-editor-v3 Overrides (Targeting child component internals via :deep) === */
.markdown-content {
    background: transparent !important;
    font-size: inherit !important;
    line-height: inherit !important;
}

.markdown-content :deep(.md-editor-preview) {
    padding: 0 !important;
    background: transparent !important;
}

/* KaTeX \tag: katex.css abs-positions it, escaping the scroll container and
   pinning to the screen edge (overlaps the formula, doesn't scroll with it).
   In-flow: same nowrap line, right after the formula. */
.markdown-content :deep(.katex-html > .tag) {
    position: static !important;
    margin-left: 1em;
}

/* Markdown Color Rules */
.markdown-content:not(.prompt-markdown) :deep(p),
.markdown-content:not(.prompt-markdown) :deep(li),
.markdown-content:not(.prompt-markdown) :deep(h1),
.markdown-content:not(.prompt-markdown) :deep(h2),
.markdown-content:not(.prompt-markdown) :deep(h3),
.markdown-content:not(.prompt-markdown) :deep(h4) {
    color: var(--text-primary) !important;
}

.prompt-markdown :deep(p),
.prompt-markdown :deep(li),
.prompt-markdown :deep(h1),
.prompt-markdown :deep(h2),
.prompt-markdown :deep(h3),
.prompt-markdown :deep(h4) {
    color: var(--text-secondary) !important;
}

.markdown-content :deep(p) {
    margin: 0 0 10px 0;
}

.markdown-content :deep(p:last-child) {
    margin-bottom: 0;
}

.user-role .markdown-content :deep(a) {
    color: var(--text-primary);
    text-decoration: underline;
}

/* Fix md-editor-v3's aggressive word-breaking */
.markdown-content :deep(.md-editor-preview *) {
    word-break: normal !important;
}

/* Disable sticky code headers and fix z-index conflict with modals */
.markdown-content :deep(.md-editor-code-head) {
    position: relative !important;
    z-index: 1 !important;
}

/* Code Block Traffic Light Replacement */
.markdown-content :deep(.md-editor-code-flag span) {
    display: none !important;
}

.markdown-content :deep(.md-editor-code-flag::after) {
    content: '</>';
    color: var(--text-faded);
    font-family: monospace;
    font-size: 12px;
    font-weight: bold;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    height: 100%;
}

/* Touch devices: timestamps are never hover-revealed */
@media (hover: none) {
    .msg-time {
        opacity: 1;
    }
}
</style>