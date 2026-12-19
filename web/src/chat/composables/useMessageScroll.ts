import { ref, onMounted, onUnmounted, type Ref } from 'vue';

const UP_THRESHOLD = 56;        // Past this far into a message, Up returns to its top first
const DOWN_TOLERANCE = 8;      // Skips sub-pixel rounding on Down
const BOUNDARY_TOLERANCE = 2;  // Dead zone for the boundary flags
const SCROLL_EPSILON = 1;       // Sub-pixel scrollTop rounding tolerance for sticky/anchor release
const ANCHOR_SETTLE_MS = 500;   // Window to keep re-pinning a sibling while async content renders

export function useMessageScroll(
    containerRef: Ref<HTMLElement | null>,
    contentRef: Ref<HTMLElement | null>
) {
    const canScrollUp = ref(false);
    const canScrollDown = ref(false);

    // Tail-following flag. Released only from real scroll events
    let following = false;

    let resizeObserver: ResizeObserver | null = null;
    let anchor: { messageId: string; targetRelBottom: number; lastScrollTop: number } | null = null;
    let anchorTimer: ReturnType<typeof setTimeout> | null = null;

    // State updates
    function updateBoundaryFlags() {
        const container = containerRef.value;
        if (!container) {
            canScrollUp.value = false;
            canScrollDown.value = false;
            return;
        }
        const maxScrollTop = Math.max(0, container.scrollHeight - container.clientHeight);
        canScrollUp.value = container.scrollTop > BOUNDARY_TOLERANCE;
        canScrollDown.value = container.scrollTop < maxScrollTop - BOUNDARY_TOLERANCE;
    }

    function clearAnchor() {
        anchor = null;
        if (anchorTimer !== null) {
            clearTimeout(anchorTimer);
            anchorTimer = null;
        }
    }

    function applyAnchor() {
        const container = containerRef.value;
        if (!container || !anchor) return;
        const tile = container.querySelector<HTMLElement>(`[data-message-id="${anchor.messageId}"]`);
        if (!tile) {
            clearAnchor();
            return;
        }

        const containerTop = container.getBoundingClientRect().top;
        const tileBottom = tile.getBoundingClientRect().bottom - containerTop + container.scrollTop;
        const target = tileBottom - anchor.targetRelBottom;
        const maxScrollTop = Math.max(0, container.scrollHeight - container.clientHeight);
        container.scrollTop = Math.min(Math.max(target, 0), maxScrollTop);
        anchor.lastScrollTop = container.scrollTop;
        updateBoundaryFlags();
    }

    function handleScroll() {
        const container = containerRef.value;
        if (!container) return;
        if (anchor && Math.abs(container.scrollTop - anchor.lastScrollTop) > SCROLL_EPSILON) {
            clearAnchor();
        }
        const maxScrollTop = Math.max(0, container.scrollHeight - container.clientHeight);
        following = container.scrollTop >= maxScrollTop - SCROLL_EPSILON;
        updateBoundaryFlags();
    }

    // Content grew/shrank. Re-pin active anchor, or instant scroll when following
    function handleContentResize() {
        const container = containerRef.value;
        if (!container) return;
        if (anchor) {
            applyAnchor();
            return;
        }
        if (following) {
            container.scrollTo({
                top: container.scrollHeight - container.clientHeight,
                behavior: 'auto'
            });
        }
        updateBoundaryFlags();
    }

    // Measure the top offsets of all message tiles
    function getMessageOffsets(container: HTMLElement): number[] {
        const containerRect = container.getBoundingClientRect();
        const tiles = container.querySelectorAll<HTMLElement>('.message-tile');
        return Array.from(tiles).map(el =>
            el.getBoundingClientRect().top - containerRect.top + container.scrollTop
        );
    }

    function scrollToY(top: number, smooth: boolean = true) {
        clearAnchor();
        containerRef.value?.scrollTo({ top, behavior: smooth ? 'smooth' : 'auto' });
    }

    // Button actions
    function scrollToTop() {
        if (!canScrollUp.value) return;
        scrollToY(0);
    }

    function scrollToBottom(smooth: boolean = true) {
        clearAnchor();
        const container = containerRef.value;
        if (!container) return;
        following = true;
        const maxScrollTop = Math.max(0, container.scrollHeight - container.clientHeight);
        if (maxScrollTop <= 0) return;
        scrollToY(maxScrollTop, smooth);
    }

    function scrollPrevMessage() {
        const container = containerRef.value;
        if (!container || !canScrollUp.value) return;

        const current = container.scrollTop;
        const offsets = getMessageOffsets(container);

        let target: number | undefined;
        for (let i = offsets.length - 1; i >= 0; i--) {
            if (offsets[i] < current - UP_THRESHOLD) {
                target = offsets[i];
                break;
            }
        }

        scrollToY(target ?? 0);
    }

    function scrollNextMessage() {
        const container = containerRef.value;
        if (!container || !canScrollDown.value) return;

        const current = container.scrollTop;
        const maxScrollTop = container.scrollHeight - container.clientHeight;
        const offsets = getMessageOffsets(container);

        const target = offsets.find(y => y > current + DOWN_TOLERANCE);
        scrollToY(target ?? maxScrollTop);
    }

    // Bring a tile fully into view
    function scrollMessageIntoView(messageId: string) {
        const container = containerRef.value;
        if (!container) return;
        const tile = container.querySelector<HTMLElement>(`[data-message-id="${messageId}"]`);
        if (!tile) return;

        const containerTop = container.getBoundingClientRect().top;
        const tileTop = tile.getBoundingClientRect().top - containerTop;
        const tileBottom = tile.getBoundingClientRect().bottom - containerTop;

        if (tileTop < 0) {
            scrollToY(container.scrollTop + tileTop);
        } else if (tileBottom > container.clientHeight) {
            scrollToY(container.scrollTop + tileBottom - container.clientHeight);
        }
    }

    function getTileRelBottom(messageId: string): number | null {
        const container = containerRef.value;
        if (!container) return null;
        const tile = container.querySelector<HTMLElement>(`[data-message-id="${messageId}"]`);
        if (!tile) return null;
        return tile.getBoundingClientRect().bottom - container.getBoundingClientRect().top;
    }

    function anchorTileBottom(messageId: string, targetRelBottom: number) {
        clearAnchor();
        following = false;
        anchor = {
            messageId,
            targetRelBottom,
            lastScrollTop: containerRef.value?.scrollTop ?? 0
        };
        applyAnchor();
        if (anchor) {
            anchorTimer = setTimeout(clearAnchor, ANCHOR_SETTLE_MS);
        }
    }

    onMounted(() => {
        const container = containerRef.value;
        if (!container) return;

        container.addEventListener('scroll', handleScroll, { passive: true });

        resizeObserver = new ResizeObserver(handleContentResize);
        resizeObserver.observe(container);
        if (contentRef.value) {
            resizeObserver.observe(contentRef.value);
        }
        updateBoundaryFlags(); // No acquire at mount: fresh views start un-followed
    });

    onUnmounted(() => {
        clearAnchor();
        containerRef.value?.removeEventListener('scroll', handleScroll);
        resizeObserver?.disconnect();
    });

    return {
        canScrollUp,
        canScrollDown,
        scrollToTop,
        scrollToBottom,
        scrollPrevMessage,
        scrollNextMessage,
        scrollMessageIntoView,
        getTileRelBottom,
        anchorTileBottom
    };
}