import { ref } from 'vue';
import { useMessageStore } from '../stores/message';
import { useAttachmentDrafts } from './useAttachmentDrafts';
import { Message } from '@/types';

export function useMessageEdit() {
    const messageStore = useMessageStore();
    const {
        drafts: editingDrafts,
        readyAttachmentIds,
        hasBlockingDrafts,
        addFiles: addEditFiles,
        removeDraft: removeEditDraft,
        retryDraft: retryEditDraft,
        seedExisting,
        clearDrafts
    } = useAttachmentDrafts();

    const editingMessageId = ref<string | null>(null);
    const editingText = ref('');

    function startEdit(message: Message) {
        editingMessageId.value = message.id;
        editingText.value = message.content || '';
        if (message.role === 'user') {
            seedExisting(message.attachments ?? []);
        } else {
            clearDrafts();
        }
    }

    function cancelEdit() {
        editingMessageId.value = null;
        editingText.value = '';
        clearDrafts();
    }

    async function saveEdit(message: Message, shouldGenerate: boolean) {
        const isUser = message.role === 'user';
        if (isUser && hasBlockingDrafts.value) return;

        const attachmentIds = isUser ? [...readyAttachmentIds.value] : [];
        const hasText = editingText.value.trim().length > 0;
        if (!hasText && attachmentIds.length === 0) {
            cancelEdit();
            return;
        }

        const originalIds = message.attachments?.map(a => a.id) ?? [];
        const sameAttachments = !isUser || (
            attachmentIds.length === originalIds.length &&
            attachmentIds.every((id, i) => id === originalIds[i])
        );
        if (editingText.value === (message.content ?? '') && sameAttachments) {
            cancelEdit();
            return;
        }

        const newMsgId = await messageStore.appendMessage(
            message.parent_id!,
            editingText.value,
            message.role as 'user' | 'assistant',
            attachmentIds
        );
        cancelEdit();

        if (newMsgId && shouldGenerate) {
            messageStore.generateMessage(newMsgId);
        }
    }

    return {
        editingMessageId,
        editingText,
        editingDrafts,
        startEdit,
        cancelEdit,
        saveEdit,
        addEditFiles,
        removeEditDraft,
        retryEditDraft
    };
}