import { ref, computed } from 'vue';
import { AttachmentDraft, AttachmentMeta } from '@/types';
import { useAttachmentStore } from '../stores/attachment';

// Mirrors of backend caps (routers/attachments.py MAX_ATTACHMENT_SIZE,
// routers/messages.py MAX_MESSAGE_ATTACHMENTS). Personal scale, no config endpoint —
// keep in sync when the backend constants change.
const MAX_FILE_SIZE = 25 * 1024 * 1024;
const MAX_DRAFTS = 8;
const ALLOWED_MIME_TYPES = new Set([
    'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'application/pdf'
]);

let localIdCounter = 0;

function nextLocalId(): string {
    return `att-${Date.now()}-${localIdCounter++}`;
}

export function useAttachmentDrafts() {
    const attachmentStore = useAttachmentStore();
    const drafts = ref<AttachmentDraft[]>([]);

    const readyAttachmentIds = computed(() =>
        drafts.value.filter(d => d.status === 'done' && d.meta).map(d => d.meta!.id)
    );
    const isUploading = computed(() => drafts.value.some(d => d.status === 'uploading'));
    const hasBlockingDrafts = computed(() =>
        drafts.value.some(d => d.status === 'uploading' || d.status === 'error')
    );

    async function uploadDraft(localId: string) {
        const draft = drafts.value.find(d => d.localId === localId);
        if (!draft || draft.status !== 'uploading' || !draft.file) return;

        try {
            const meta = await attachmentStore.uploadFile(draft.file);
            // Re-resolve: the draft may have been removed while the request was in flight
            const target = drafts.value.find(d => d.localId === localId);
            if (!target) return; // Discarded — the orphaned blob is purged server-side within 24h

            target.meta = meta;
            target.status = 'done';
        } catch (error) {
            const target = drafts.value.find(d => d.localId === localId);
            if (target) {
                target.status = 'error';
                target.error = error instanceof Error ? error.message : 'Upload failed';
            }
        }
    }

    function addFiles(files: File[]) {
        for (const file of files) {
            if (drafts.value.length >= MAX_DRAFTS) {
                console.warn('Attachment draft cap reached; ignoring further files.');
                break;
            }
            const localId = nextLocalId();

            // Client fast-fail pre-checks (UX only; the server's magic-number check remains the authority)
            if (file.size > MAX_FILE_SIZE) {
                drafts.value.push({
                    localId, file, status: 'error',
                    error: `File exceeds ${MAX_FILE_SIZE / (1024 * 1024)} MB`
                });
                continue;
            }
            if (!ALLOWED_MIME_TYPES.has(file.type)) {
                drafts.value.push({ localId, file, status: 'error', error: 'Unsupported file type' });
                continue;
            }

            drafts.value.push({ localId, file, status: 'uploading' });
            void uploadDraft(localId);
        }
    }

    function removeDraft(localId: string) {
        drafts.value = drafts.value.filter(d => d.localId !== localId);
    }

    function retryDraft(localId: string) {
        const draft = drafts.value.find(d => d.localId === localId);
        if (!draft || draft.status !== 'error' || !draft.file) return;
        draft.status = 'uploading';
        draft.error = undefined;
        void uploadDraft(localId);
    }

    function seedExisting(attachments: AttachmentMeta[]) {
        drafts.value = attachments.map(meta => ({
            localId: nextLocalId(),
            status: 'done',
            meta
        }));
    }

    function clearDrafts() {
        drafts.value = [];
    }

    return {
        drafts,
        readyAttachmentIds,
        isUploading,
        hasBlockingDrafts,
        addFiles,
        removeDraft,
        retryDraft,
        seedExisting,
        clearDrafts
    };
}