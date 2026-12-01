import { useLayoutEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

/** 从经营卡或直链定位相关结果，保留历史返回位置和用户主动浏览。 */
export function useDashboardEntryAnchor(
  targetId: string,
  ready: boolean,
  failed: boolean,
  upstreamSectionId?: string,
) {
  const { hash, key } = useLocation();
  const navigation = useNavigationType();
  const entering = useRef(hash === `#${targetId}` && (navigation !== "POP" || key === "default"));
  const session = useRef<AbortController | null>(null);
  const aligned = useRef(false);

  useLayoutEffect(() => {
    if (!entering.current) return;
    const controller = new AbortController();
    session.current = controller;
    const cancel = () => controller.abort();
    for (const interaction of ["wheel", "touchmove", "pointerdown", "keydown", "resize"]) {
      window.addEventListener(interaction, cancel, { passive: true, signal: controller.signal });
    }
    return cancel;
  }, []);

  useLayoutEffect(() => {
    const controller = session.current;
    if (!controller || controller.signal.aborted) return;
    if (hash !== `#${targetId}` || failed) {
      controller.abort();
      return;
    }
    const target = document.getElementById(targetId);
    if (!ready || !target) return;
    const align = () => target.scrollIntoView?.({ block: "start", behavior: "instant" });
    if (!aligned.current) {
      aligned.current = true;
      align();
    }
    const layout = upstreamSectionId
      ? document.getElementById(upstreamSectionId)
      : (target.closest("main") ?? target.parentElement);
    if (!layout) return;

    // 筛选目录、评分或图表可能晚到。仅在目标标题离开视口时校正。
    const headingId = target.getAttribute("aria-labelledby");
    const heading =
      (headingId && document.getElementById(headingId)) ||
      target.querySelector("h1,h2,h3") ||
      target.firstElementChild ||
      target;
    const observer = new ResizeObserver(() => {
      const position = heading.getBoundingClientRect();
      if (!controller.signal.aborted && (position.top < 0 || position.bottom > window.innerHeight))
        align();
    });
    const stop = () => observer.disconnect();
    observer.observe(layout);
    controller.signal.addEventListener("abort", stop, { once: true });
    return () => {
      stop();
      controller.signal.removeEventListener("abort", stop);
    };
  }, [hash, targetId, ready, failed, upstreamSectionId]);
}
