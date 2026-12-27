<template>
    <div class="app-layout">
        <Sidebar 
            :class="{ open: isSidebarOpen }"
            @openPromptLibrary="openPromptLibrary" 
            @navigate="onNavigate"
            @openSettings="openSettings"
        />
        <div v-if="isSidebarOpen" class="sidebar-backdrop" @click="isSidebarOpen = false"></div>
        <main class="main-area">
            <GenerationConfigBar @toggle-sidebar="isSidebarOpen = !isSidebarOpen" />
            <div class="content-region">
                <NewChatArea
                    v-if="!conversationStore.currentConversationId"
                    :systemPrompt="systemPrompt"
                    @update:systemPrompt="systemPrompt = $event"
                    @openLibrary="isPromptLibraryVisible = true"
                />
                <!-- Set a key so the instance is recreated when the conversation changes -->
                <MessageList v-else :key="conversationStore.currentConversationId ?? 'none'" ref="messageListRef" @scroll-state="scrollState = $event" />
                <InputArea 
                    :modelValue="inputText" 
                    @update:modelValue="inputText = $event"
                    :developerPrompt="developerPrompt"
                    @update:developerPrompt="developerPrompt = $event"
                    :drafts="drafts"
                    @files-added="addFiles"
                    @remove-draft="removeDraft"
                    @retry-draft="retryDraft"
                    :availableTools="toolsStore.tools"
                    :enabledTools="toolsStore.enabledTools"
                    @toggle-tool="toolsStore.toggleTool"
                    @send="send"
                    @cancel="cancel"
                    @openLibrary="isPromptLibraryVisible = true"
                    :isStreaming="messageStore.isStreaming"
                    :showScrollNav="!!conversationStore.currentConversationId"
                    :canScrollUp="scrollState.canScrollUp"
                    :canScrollDown="scrollState.canScrollDown"
                    @scroll-top="messageListRef?.scrollToTop()"
                    @scroll-prev="messageListRef?.scrollPrevMessage()"
                    @scroll-next="messageListRef?.scrollNextMessage()"
                    @scroll-bottom="messageListRef?.scrollToBottom()"
                />
            </div>
        </main>
        <PromptLibraryModal 
            :isVisible="isPromptLibraryVisible" 
            @close="isPromptLibraryVisible = false" 
        />
        <SettingsModal 
            v-if="isSettingsVisible && authStore.user" 
            :username="authStore.user.username" 
            :stream-refresh-interval="messageStore.streamRefreshInterval"
            @update:streamRefreshInterval="messageStore.streamRefreshInterval = $event"
            @close="isSettingsVisible = false" 
            @logout="handleLogout"
        />
    </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import Sidebar from './components/sidebar/Sidebar.vue';
import NewChatArea from './components/NewChatArea.vue';
import MessageList from './components/MessageList.vue';
import InputArea from './components/InputArea.vue';
import PromptLibraryModal from './components/prompts/PromptLibraryModal.vue';
import GenerationConfigBar from './components/generation_config/GenerationConfigBar.vue';
import SettingsModal from '@/shared/SettingsModal.vue';
import { useConversationStore } from './stores/conversation';
import { useMessageStore } from './stores/message';
import { useToolsStore } from './stores/tools';
import { useChatEngine } from './composables/useChatEngine';
import { useAuthStore } from '@/auth/stores/auth';

const conversationStore = useConversationStore();
const messageStore = useMessageStore();
const toolsStore = useToolsStore();
const authStore = useAuthStore();

// The single engine instance: the composer is shell-level chrome, so its
// orchestrator lives here — never unmounted, shared by every view.
const { 
    isPromptLibraryVisible,
    inputText,
    systemPrompt,
    developerPrompt,
    drafts,
    addFiles,
    removeDraft,
    retryDraft,
    initialize, 
    navigate,
    send,
    cancel
} = useChatEngine();

const isSettingsVisible = ref(false);

const isSidebarOpen = ref(false);

const messageListRef = ref<InstanceType<typeof MessageList> | null>(null);
const scrollState = ref({ canScrollUp: false, canScrollDown: false });

function onNavigate(id: string | null) {
    isSidebarOpen.value = false; // Auto-close the drawer after any navigation
    navigate(id);
}

function openSettings() {
    isSidebarOpen.value = false;
    isSettingsVisible.value = true;
}

function openPromptLibrary() {
    isSidebarOpen.value = false;
    isPromptLibraryVisible.value = true;
}

function handleLogout() {
    isSettingsVisible.value = false;
    authStore.logout();
}

onMounted(() => {
    initialize();
    toolsStore.fetchTools();
});
</script>

<style scoped>
.app-layout {
    display: flex;
    height: 100vh;
    height: 100dvh;
    width: 100%;
    background: var(--bg-primary);
    color: var(--text-primary);
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}

.main-area {
    flex: 1;
    min-width: 0; /* Allow shrinking below the config bar's intrinsic width — kills the ~740px page floor */
    display: flex;
    flex-direction: column;
    position: relative;
}

.content-region {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    justify-content: flex-end; /* Composer alone in flow (welcome case) -> pinned to bottom */
    position: relative;        /* Reference frame for the welcome overlay */
}

.sidebar-backdrop {
    display: none;
}

@media (max-width: 768px) {
    .sidebar-backdrop {
        display: block;
        position: fixed;
        inset: 0;
        background: rgba(0, 0, 0, 0.5);
        z-index: 800;
    }
}
</style>