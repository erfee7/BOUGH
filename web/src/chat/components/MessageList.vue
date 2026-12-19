<template>
    <div class="messages-container" ref="messagesContainer">
        <div ref="messagesContent">
            <ChatMessage 
                v-for="msg in messageStore.activePath" 
                :key="msg.id"
                :data-message-id="msg.id"
                :message="msg" 
                :siblingInfo="getSiblingInfoUtil(msg.id, messageStore.messages)"
                :isEditing="editingMessageId === msg.id"
                :editingText="editingText"
                :editingDrafts="editingMessageId === msg.id ? editingDrafts : []"
                @update:editingText="editingText = $event"
                @edit-files-added="addEditFiles"
                @edit-remove-draft="removeEditDraft"
                @edit-retry-draft="retryEditDraft"
                @switch-sibling="(direction: 'prev' | 'next') => handleSwitchSibling(msg, direction)"
                @generate="messageStore.generateMessage(msg.id)"
                @start-edit="startEdit(msg)"
                @cancel-edit="cancelEdit()"
                @save-edit="(shouldGenerate: boolean) => saveEdit(msg, shouldGenerate)"
                @load-config="generationConfigStore.loadFromCreationData(msg.creation_data, presetStore.presets)"
            />
            <div v-if="messageStore.messages.length > 0" class="conversation-cost">
                Path ${{ pathCost.toFixed(4) }} · Total ${{ totalCost.toFixed(4) }}
            </div>
        </div>
    </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onUnmounted, nextTick } from 'vue';
import ChatMessage from './message/ChatMessage.vue';
import { useMessageStore } from '../stores/message';
import { useMessageEdit } from '../composables/useMessageEdit';
import { useGenerationConfigStore } from '../stores/generationConfig';
import { usePresetStore } from '../stores/preset';
import { useMessageScroll } from '../composables/useMessageScroll';
import { getSiblingInfo as getSiblingInfoUtil } from '../utils/branchingUtils';
import { sumMessageCosts } from '../utils/costUtils';
import type { Message } from '@/types';

const messageStore = useMessageStore();
const generationConfigStore = useGenerationConfigStore();
const presetStore = usePresetStore();

const {
    editingMessageId,
    editingText,
    editingDrafts,
    startEdit,
    cancelEdit,
    saveEdit,
    addEditFiles,
    removeEditDraft,
    retryEditDraft
} = useMessageEdit();

const pathCost = computed(() => sumMessageCosts(messageStore.activePath));
const totalCost = computed(() => sumMessageCosts(messageStore.messages));

const emit = defineEmits<{
    (e: 'scroll-state', state: { canScrollUp: boolean; canScrollDown: boolean }): void
}>();

const messagesContainer = ref<HTMLElement | null>(null);
const messagesContent = ref<HTMLElement | null>(null);

const {
    canScrollUp,
    canScrollDown,
    scrollToTop,
    scrollToBottom,
    scrollPrevMessage,
    scrollNextMessage,
    scrollMessageIntoView,
    getTileRelBottom,
    anchorTileBottom
} = useMessageScroll(messagesContainer, messagesContent);

watch([canScrollUp, canScrollDown], ([up, down]) => {
    emit('scroll-state', { canScrollUp: up, canScrollDown: down });
}, { immediate: true });

onUnmounted(() => {
    emit('scroll-state', { canScrollUp: false, canScrollDown: false });
});

// Judge whether the active leaf changing is due to an append
let prevMessages: Message[] = messageStore.messages;
let prevLength = messageStore.messages.length;

watch(() => messageStore.activeLeafId, (newLeafId) => {
    const appended =
        prevMessages === messageStore.messages &&
        messageStore.messages.length > prevLength;
    prevMessages = messageStore.messages;
    prevLength = messageStore.messages.length;

    if (!newLeafId || !appended) return;
    nextTick(() => scrollToBottom());
});

// Wait for EditArea before scrolling to it
watch(editingMessageId, async (id) => {
    if (!id) return;
    await nextTick();
    scrollMessageIntoView(id);
});

// Branch switch: pin the switched message's footer at the same screen position
async function handleSwitchSibling(msg: Message, direction: 'prev' | 'next') {
    const index = messageStore.activePath.findIndex(m => m.id === msg.id);
    const relOld = getTileRelBottom(msg.id);

    messageStore.switchSibling(msg.id, direction);

    if (relOld === null || index === -1) return;
    await nextTick();

    const newMsg = messageStore.activePath[index];
    if (!newMsg) return;
    anchorTileBottom(newMsg.id, relOld);
}

defineExpose({
    scrollToTop,
    scrollToBottom,
    scrollPrevMessage,
    scrollNextMessage
});
</script>

<style scoped>
.messages-container {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 0 2% 24px;
    scrollbar-width: thin;
    scrollbar-color: var(--bg-tertiary) transparent;
}

.messages-container::-webkit-scrollbar {
    width: 6px;
}

.messages-container::-webkit-scrollbar-thumb {
    background-color: var(--bg-tertiary);
    border-radius: 3px;
}

.conversation-cost {
    margin-top: 12px;
    text-align: center;
    font-family: monospace;
    font-size: 12px;
    color: var(--text-muted);
}
</style>