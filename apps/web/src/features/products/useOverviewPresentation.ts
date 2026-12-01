import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocation, useNavigationType } from "react-router-dom";
import type { Board } from "./contracts";
import type { Scope } from "./scope";

type Snapshot = { data: Board; scope: Scope; version: string; key: string };

/** 商品卡或直接链接进入时，定位本次风险结果；返回历史位置及用户主动浏览优先。 */
export function useRiskEntryAnchor(ready: boolean, failed: boolean) {
  const { hash, key } = useLocation();
  const navigation = useNavigationType();
  const entering = useRef(hash === "#risk" && (navigation !== "POP" || key === "default"));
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
    if (hash !== "#risk" || failed) {
      controller.abort();
      return;
    }
    const risk = document.getElementById("risk");
    if (!ready || !risk) return;
    const align = () => risk.scrollIntoView?.({ block: "start", behavior: "instant" });
    if (!aligned.current) {
      aligned.current = true;
      align();
    }
    // 评分卡在清单上方异步撑高。仅在标题退出视口时校正，首次主动交互就结束跟随。
    const scores = document.getElementById("product-scores");
    if (!scores) return;
    const observer = new ResizeObserver(() => {
      const title = document.getElementById("risk-title")?.getBoundingClientRect();
      if (
        !controller.signal.aborted &&
        title &&
        (title.top < 0 || title.bottom > window.innerHeight)
      )
        align();
    });
    const stop = () => observer.disconnect();
    observer.observe(scores);
    controller.signal.addEventListener("abort", stop, { once: true });
    return () => {
      stop();
      controller.signal.removeEventListener("abort", stop);
    };
  }, [hash, ready, failed]);
}

/** 总览新结果到达前保留同版本的上次完整展示；数值和它的筛选说明始终一起切换。
 * 更新期间保留原范围说明并标记aria-busy；失败提供反馈，不把旧结果解释为新筛选已完成。
 */
export function useOverviewPresentation(data: Board | undefined, scope: Scope, version: string) {
  const key = JSON.stringify(scope);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  if (data && (snapshot?.data !== data || snapshot.key !== key || snapshot.version !== version)) {
    setSnapshot({ data, scope, version, key });
  }
  const visible = snapshot?.version === version ? snapshot : null;
  return { data: data ?? visible?.data, scope: data ? scope : (visible?.scope ?? scope) };
}

/** 仅保持用户正在操作的总览筛选位置；主动滚动、离开筛选或调整视口后不再校正。 */
export function useFilterScrollAnchor(data: Board | undefined, settled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ top: number; data: Board | undefined } | null>(null);
  const capture = () => {
    if (anchor.current) return;
    const rect = ref.current?.getBoundingClientRect();
    if (rect && rect.bottom > 0 && rect.top < window.innerHeight) {
      anchor.current = { top: rect.top, data };
    }
  };
  useEffect(() => {
    const cancel = () => {
      anchor.current = null;
    };
    const scroll = (event: Event) => {
      // 滚动候选列表不是浏览页面，仍需保持筛选框的位置。
      if (
        event.target instanceof Element &&
        event.target.closest(".ant-select-dropdown, .ant-picker-dropdown")
      )
        return;
      cancel();
    };
    const outside = (event: Event) => {
      const target = event.target;
      if (
        target instanceof Element &&
        !ref.current?.contains(target) &&
        !target.closest(".ant-select-dropdown, .ant-picker-dropdown")
      )
        cancel();
    };
    const key = (event: KeyboardEvent) => {
      if (
        ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key) &&
        !(
          event.target instanceof Element &&
          event.target.closest("input, textarea, [role=combobox]")
        )
      )
        cancel();
    };
    window.addEventListener("wheel", scroll, { passive: true });
    window.addEventListener("touchmove", scroll, { passive: true });
    window.addEventListener("resize", cancel);
    window.addEventListener("pointerdown", outside);
    window.addEventListener("focusin", outside);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("wheel", scroll);
      window.removeEventListener("touchmove", scroll);
      window.removeEventListener("resize", cancel);
      window.removeEventListener("pointerdown", outside);
      window.removeEventListener("focusin", outside);
      window.removeEventListener("keydown", key);
    };
  }, []);
  useLayoutEffect(() => {
    const current = anchor.current;
    if (!current || !ref.current) return;
    const delta = ref.current.getBoundingClientRect().top - current.top;
    if (Math.abs(delta) > 0.5) window.scrollBy({ top: delta, behavior: "instant" });
    // 防抖期间旧数据仍在，不能提前解除锚点；成功/失败完成后才结束这一轮。
    if (settled && (data !== current.data || !data)) anchor.current = null;
  }, [data, settled]);
  return { ref, capture };
}
