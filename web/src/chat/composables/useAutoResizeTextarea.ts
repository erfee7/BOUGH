import { ref, watch, nextTick } from 'vue';

export function useAutoResizeTextarea(valueGetter: () => string) {
    const textareaRef = ref<HTMLTextAreaElement | null>(null);

    function adjustHeight() {
        const el = textareaRef.value;
        if (!el) return;

        // Hold the parent's height while collapsing the textarea to 'auto'.
        // Reading el.scrollHeight forces a synchronous reflow; without this lock,
        // the parent shrinks transiently, causing sibling scroll containers (e.g. MessageList)
        // to clamp scrollTop upward and fire a false scroll event.
        const parent = el.parentElement;
        const prevMinHeight = parent?.style.minHeight ?? '';
        if (parent) {
            parent.style.minHeight = getComputedStyle(parent).height;
        }

        el.style.height = 'auto'; // Reset height to recalculate accurately
        el.style.height = `${el.scrollHeight}px`;

        if (parent) {
            parent.style.minHeight = prevMinHeight;
        }
    }

    // Watch the value so external changes (clearing input, loading edit) trigger resize
    // { immediate: true } ensures it fires on initial mount/load
    watch(valueGetter, () => {
        nextTick(adjustHeight);
    }, { immediate: true });
    
    return {
        textareaRef,
        adjustHeight
    };
}