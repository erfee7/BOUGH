<template>
    <div class="tools-menu-container" ref="containerRef">
        <button
            @click="isOpen = !isOpen"
            class="btn-icon toggle-tools-btn"
            :class="{ 'active': isOpen || enabledTools.length > 0 }"
            title="Toggle Tools"
        >
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" v-html="ICONS.wrench"></svg>
            <span v-if="enabledTools.length > 0" class="tools-badge">{{ enabledTools.length }}</span>
        </button>

        <Transition name="fade">
            <div v-if="isOpen" class="tools-popover">
                <div class="tools-popover-header">Tools</div>
                <div class="tools-popover-list">
                    <label v-for="tool in availableTools" :key="tool.name" class="tool-option">
                        <input
                            type="checkbox"
                            :checked="enabledTools.includes(tool.name)"
                            @change="emit('toggle-tool', tool.name)"
                        />
                        <div class="tool-option-info">
                            <span class="tool-option-name">{{ tool.name }}</span>
                            <span v-if="tool.description" class="tool-option-desc">{{ tool.description }}</span>
                        </div>
                    </label>
                </div>
            </div>
        </Transition>
    </div>
</template>

<script setup lang="ts">
import { ref, watch, onUnmounted } from 'vue';
import { ToolInfo } from '@/types';
import { ICONS } from '@/icons';

defineProps<{
    availableTools: ToolInfo[];
    enabledTools: string[];
}>();

const emit = defineEmits<{
    (e: 'toggle-tool', name: string): void;
}>();

const isOpen = ref(false);
const containerRef = ref<HTMLElement | null>(null);

function handleClickOutside(event: MouseEvent) {
    if (containerRef.value && !containerRef.value.contains(event.target as Node)) {
        isOpen.value = false;
    }
}

watch(isOpen, (open) => {
    if (open) {
        document.addEventListener('click', handleClickOutside);
    } else {
        document.removeEventListener('click', handleClickOutside);
    }
});

onUnmounted(() => {
    document.removeEventListener('click', handleClickOutside);
});
</script>

<style scoped>
.tools-menu-container {
    position: relative;
}

.toggle-tools-btn {
    position: relative;
}

.toggle-tools-btn.active {
    background: var(--bg-tertiary);
    color: var(--accent-blue);
    border-color: var(--accent-blue);
}

.tools-badge {
    position: absolute;
    top: -4px;
    right: -4px;
    min-width: 15px;
    height: 15px;
    padding: 0 4px;
    border-radius: 999px;
    background: var(--accent-blue);
    color: white;
    font-size: 10px;
    font-weight: 700;
    line-height: 15px;
    text-align: center;
    pointer-events: none;
}

.tools-popover {
    position: absolute;
    bottom: calc(100% + 8px);
    left: 0;
    width: 300px;
    max-width: calc(100vw - 32px);
    background: var(--bg-primary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-md);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
    z-index: 20;
    overflow: hidden;
}

.tools-popover-header {
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-muted);
    border-bottom: 1px solid var(--border-default);
    user-select: none;
}

.tools-popover-list {
    max-height: 260px;
    overflow-y: auto;
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.tool-option {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 6px 8px;
    border-radius: var(--radius-sm);
    cursor: pointer;
    user-select: none;
    transition: background 0.15s;
}

.tool-option:hover {
    background: var(--bg-secondary);
}

.tool-option input[type="checkbox"] {
    margin-top: 2px;
    flex-shrink: 0;
    cursor: pointer;
    accent-color: var(--accent-blue);
}

.tool-option-info {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
}

.tool-option-name {
    font-family: monospace;
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
}

.tool-option-desc {
    font-size: 12px;
    line-height: 1.35;
    color: var(--text-muted);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
}

.fade-enter-active, .fade-leave-active {
    transition: opacity 0.15s ease, transform 0.15s ease;
}

.fade-enter-from, .fade-leave-to {
    opacity: 0;
    transform: translateY(4px);
}
</style>
