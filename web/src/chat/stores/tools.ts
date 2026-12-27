import { defineStore } from 'pinia';
import { ref } from 'vue';
import { ToolInfo } from '@/types';
import { apiFetch } from '@/utils/api';

export const useToolsStore = defineStore('tools', () => {
    const tools = ref<ToolInfo[]>([]);
    const isLoading = ref(false);
    const isInitialized = ref(false);

    async function fetchTools() {
        if (isInitialized.value || isLoading.value) return;

        isLoading.value = true;
        try {
            const response = await apiFetch('/api/chat/tools');
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            const data = await response.json();
            tools.value = data.map((t: any) => ({
                name: String(t.name),
                description: String(t.description)
            }));
            isInitialized.value = true;
        } catch (error) {
            console.error('Failed to fetch tools:', error);
        } finally {
            isLoading.value = false;
        }
    }

    return {
        tools,
        isLoading,
        isInitialized,
        fetchTools
    };
});