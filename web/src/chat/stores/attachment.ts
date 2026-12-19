import { defineStore } from 'pinia';
import { AttachmentMeta } from '@/types';
import { apiFetch } from '@/utils/api';

export const useAttachmentStore = defineStore('attachment', () => {
    /**
     * Upload a single file to the blob vault and return its server-verified metadata.
     * Throws an Error with the server detail (or status fallback) on failure.
     */
    async function uploadFile(file: File): Promise<AttachmentMeta> {
        // Never set Content-Type manually: the browser must generate the multipart boundary.
        const formData = new FormData();
        formData.append('file', file);

        const response = await apiFetch('/api/chat/attachments', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            let detail = `Upload failed (${response.status})`;
            try {
                const data = await response.json();
                if (data?.detail) detail = data.detail;
            } catch { /* non-JSON body; keep the default */ }
            throw new Error(detail);
        }

        const data = await response.json();
        // Typed API boundary: construct explicitly from raw JSON
        return {
            id: String(data.id),
            mime_type: String(data.mime_type),
            filename: String(data.filename),
            size: Number(data.size)
        };
    }

    return {
        uploadFile
    };
});