<template>
    <div class="message-details">

        <!-- Warning for edited messages -->
        <div v-if="creationData?.source === 'user'" class="empty-details">
            Message edited by user. Metadata is not available.
        </div>

        <!-- Tool execution metadata -->
        <template v-else-if="creationData?.source === 'tool'">
            <div class="detail-row" v-if="toolName">
                <span class="detail-label">Tool</span>
                <span class="detail-value">{{ toolName }}</span>
            </div>

            <div class="detail-row" v-if="executionTime !== null">
                <span class="detail-label">Duration</span>
                <span class="detail-value">{{ executionTime.toFixed(2) }}s</span>
            </div>

            <div class="detail-row" v-if="toolMetadataChips.length > 0">
                <span class="detail-label">Metadata</span>
                <div class="param-chips">
                    <span v-for="chip in toolMetadataChips" :key="chip.label" class="param-chip">
                        {{ chip.label }}: {{ chip.value }}
                    </span>
                </div>
            </div>
        </template>

        <!-- Normal stats layout -->
        <template v-else>
            <!-- Model -->
            <div class="detail-row" v-if="model">
                <span class="detail-label">Model</span>
                <div class="model-value-row">
                    <span class="detail-value">{{ model }}</span>
                    <button
                        v-if="creationData?.source === 'model'"
                        @click="handleUseConfig"
                        class="use-config-btn"
                        :class="{ 'is-used': isUsed }"
                        title="Load this message's model and parameters into generation config"
                    >
                        {{ isUsed ? 'Used' : 'Use' }}
                    </button>
                </div>
            </div>

            <!-- Parameters (Smart GUI) -->
            <div class="detail-row" v-if="parameterChips.length > 0">
                <span class="detail-label">Parameters</span>
                <div class="param-chips">
                    <span v-for="chip in parameterChips" :key="chip.label" class="param-chip">
                        {{ chip.label }}: {{ chip.value }}
                    </span>
                </div>
            </div>

            <!-- Enabled Tools -->
            <div class="detail-row" v-if="enabledTools.length > 0">
                <span class="detail-label">Tools</span>
                <div class="param-chips">
                    <span v-for="tool in enabledTools" :key="tool" class="param-chip">
                        {{ tool }}
                    </span>
                </div>
            </div>

            <!-- Tokens -->
            <div class="detail-row" v-if="promptTokens !== null || completionTokens !== null">
                <span class="detail-label">Tokens</span>
                <div class="token-breakdown">
                    <span v-if="promptTokens !== null">In: {{ promptTokens }}</span>
                    <span v-if="completionTokens !== null">
                        Out: {{ completionTokens }}
                        <span v-if="reasoningTokens > 0" class="sub-token">(Reasoning: {{ reasoningTokens }})</span>
                    </span>
                </div>
            </div>

            <!-- Generation Time & Speed -->
            <div class="detail-row" v-if="generationTime !== null">
                <span class="detail-label">Speed</span>
                <div class="speed-breakdown">
                    <span>{{ generationTime.toFixed(2) }}s</span>
                    <span v-if="throughput !== null">{{ throughput.toFixed(2) }} tok/s</span>
                </div>
            </div>

            <!-- Cost -->
            <div class="detail-row" v-if="cost !== null">
                <span class="detail-label">Cost</span>
                <span class="detail-value">
                    ${{ formattedCost }}
                    <span v-if="isByok" class="byok-badge"
                          title="Billed directly by the upstream provider via your own API key">
                        BYOK
                    </span>
                </span>
            </div>
        </template>
    </div>
</template>

<script setup lang="ts">
import { getMessageCost } from '../../utils/costUtils';
import { computed, ref, onUnmounted } from 'vue';

const props = defineProps<{
    creationData?: any,
    metadata?: any,
    status?: string
}>();

const model = computed(() => props.creationData?.model);
const enabledTools = computed<string[]>(() => {
    const tools = props.creationData?.tools;
    return Array.isArray(tools) ? tools : [];
});

const toolName = computed(() => props.creationData?.tool_name ?? null);
const executionTime = computed(() => props.metadata?.server_metrics?.execution_time ?? null);
const toolMetadataChips = computed(() => {
    if (!props.metadata || typeof props.metadata !== 'object') return [];
    return Object.entries(props.metadata)
        .filter(([key]) => key !== 'server_metrics')
        .map(([key, value]) => ({
            label: key,
            value: JSON.stringify(value)
        }));
});

const emit = defineEmits<{
    (e: 'load-config'): void
}>();

const isUsed = ref(false);
let usedTimer: ReturnType<typeof setTimeout> | null = null;

function handleUseConfig() {
    emit('load-config');
    isUsed.value = true;
    if (usedTimer) clearTimeout(usedTimer);
    usedTimer = setTimeout(() => {
        isUsed.value = false;
        usedTimer = null;
    }, 2000);
}

onUnmounted(() => {
    if (usedTimer) clearTimeout(usedTimer);
});

// Smart GUI for arbitrary parameters
const parameterChips = computed(() => {
    const params = props.creationData?.parameters;
    if (!params || typeof params !== 'object' || Object.keys(params).length === 0) {
        return [];
    }
    return Object.entries(params).map(([key, value]) => ({
        // JSON objects stay exactly as-is to avoid confusion
        label: key,
        value: JSON.stringify(value)
    }));
});

const promptTokens = computed(() => props.metadata?.prompt_tokens ?? null);
const completionTokens = computed(() => props.metadata?.completion_tokens ?? null);
const reasoningTokens = computed(() => props.metadata?.completion_tokens_details?.reasoning_tokens ?? 0);

const isByok = computed(() => props.metadata?.is_byok === true);
const cost = computed(() => getMessageCost(props.metadata));
const formattedCost = computed(() => {
    if (cost.value === null) return '0';
    // Show 6 decimal places for precise LLM costs
    return cost.value.toFixed(6);
});

// Time & Throughput
const generationTime = computed(() => props.metadata?.server_metrics?.generation_time ?? null);
const throughput = computed(() => {
    if (generationTime.value !== null && generationTime.value > 0 && completionTokens.value !== null) {
        return completionTokens.value / generationTime.value;
    }
    return null;
});
</script>

<style scoped>
.message-details {
    position: absolute;
    bottom: 100%;
    left: 57px; /* Offset slightly from the left edge */
    margin-bottom: 8px;
    
    background: var(--bg-primary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-md);
    padding: 12px 16px;
    font-size: 13px;
    color: var(--text-secondary);
    display: flex;
    flex-direction: column;
    gap: 8px;
    
    /* Give it more space to breathe */
    min-width: 260px;
    max-width: 360px; 
    
    box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.3), 0 2px 4px -1px rgba(0, 0, 0, 0.2);
    z-index: 10;
    display: grid;
    grid-template-columns: auto 1fr; /* Label column hugs the longest label; values share one edge */
    align-items: center;
    gap: 8px 12px; /* row column */
}

.detail-row {
    display: contents;
}

.detail-label {
    font-weight: 600;
    color: var(--text-muted);
    font-size: 12px;
    letter-spacing: normal;
}

.detail-value {
    color: var(--text-primary);
    font-family: monospace;
    /* Ensure long model names wrap properly instead of overflowing */
    overflow-wrap: anywhere;
    word-break: break-all;
}

.empty-details {
    grid-column: 1 / -1;
}

.param-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}

.param-chip {
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-sm);
    padding: 2px 8px;
    font-size: 12px;
    color: var(--accent-blue);
}

.byok-badge {
    display: inline-block;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    color: var(--accent-blue);
    border-radius: var(--radius-sm);
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 600;
    margin-left: 6px;
    vertical-align: middle;
    cursor: help;
}

/* Hang the reasoning token as a visual sub-detail of "Out:" */
.token-breakdown {
    padding-left: 1.2em; /* Roughly matches "In: " / "Out: " prefix width */
    text-indent: -1.2em;
}

.token-breakdown, .speed-breakdown {
    display: inline; /* Continuous text: wraps as one piece instead of flex items */
    color: var(--text-primary);
    font-family: monospace;
}

.token-breakdown span + span,
.speed-breakdown span + span {
    margin-left: 16px; /* Replaces the former flex gap */
}

.sub-token {
    color: var(--text-muted);
    font-size: 11px;
    margin-left: 4px;
}

.model-value-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    min-width: 0;
}

.model-value-row .detail-value {
    min-width: 0;
}

.use-config-btn {
    flex-shrink: 0;
    min-width: 48px;
    text-align: center;
    background: var(--bg-secondary);
    border: 1px solid var(--border-default);
    border-radius: var(--radius-sm);
    color: var(--text-secondary);
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: color 0.2s, background 0.2s, border-color 0.2s;
}

.use-config-btn:hover {
    color: var(--text-primary);
    background: var(--bg-tertiary);
    border-color: var(--accent-blue);
}

.use-config-btn.is-used {
    color: var(--accent-green);
    border-color: var(--accent-green);
}

@media (max-width: 768px) {
    .message-details {
        left: 0;
        right: auto;         /* Let it size to content instead of stretching */
        min-width: 0;
        max-width: 100%;     /* Hard cap at tile width */
        width: fit-content;  /* Hug content up to the max-width cap */
    }
}
</style>