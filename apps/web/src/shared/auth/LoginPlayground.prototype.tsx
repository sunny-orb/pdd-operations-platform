/** 临时视觉原型：在 /login?playground=1&variant=A 比较五种布局；仅开发环境装载。 */
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckOutlined,
  DesktopOutlined,
  ExpandOutlined,
  HeartFilled,
  HeartOutlined,
  MobileOutlined,
  CloseOutlined,
  CopyOutlined,
} from "@ant-design/icons";
import "./login-playground.prototype.css";

const variants = [
  { key: "A", name: "留白字境", description: "文字主导 · 轻盈留白", tone: "minimal" },
  { key: "B", name: "流光分屏", description: "流动曲线 · 左右分屏", tone: "blueprint" },
  { key: "C", name: "深蓝静谧", description: "深蓝光晕 · 简洁登录区", tone: "console" },
  { key: "D", name: "蓝色切面", description: "非对称排版 · 圆弧切面", tone: "poster" },
  { key: "E", name: "云雾悬浮", description: "柔和光雾 · 居中卡片", tone: "paper" },
] as const;

function Brand() {
  return (
    <div className="lp-brand">
      <img src="/favicon.svg" width={26} height={26} alt="" aria-hidden />
      <span>拼多多运营平台</span>
    </div>
  );
}
function LoginAction({ onPreview }: { onPreview: () => void }) {
  return (
    <div className="lp-action-group">
      <button className="lp-login-action" onClick={onPreview}>
        <span>使用飞书登录</span>
        <ArrowRightOutlined aria-hidden />
      </button>
      <p className="lp-session-note">使用公司飞书账号继续</p>
    </div>
  );
}
function Modules() {
  return <div className="lp-modules">商品 · 推广 · 销售 · 售后</div>;
}
function LoginCopy() {
  return (
    <>
      <h1>
        <span className="lp-title-prefix">登录</span>
        <span>运营工作台</span>
      </h1>
      <p className="lp-intro">经营全貌，一处掌握</p>
    </>
  );
}
function RibbonArt() {
  return (
    <svg className="lp-ribbon-art" viewBox="0 0 600 650" fill="none" aria-hidden>
      <defs>
        <linearGradient
          id="login-ribbon"
          x1="60"
          y1="70"
          x2="535"
          y2="610"
          gradientUnits="userSpaceOnUse"
        >
          <stop stopColor="#e8f2ff" />
          <stop offset=".28" stopColor="#9fc5ff" />
          <stop offset=".58" stopColor="#3980e1" />
          <stop offset=".8" stopColor="#77aafa" />
          <stop offset="1" stopColor="#dbeaff" />
        </linearGradient>
      </defs>
      <path
        d="M680 35C383-30 98 65 153 227C190 335 462 282 463 415C463 560 217 635-93 555"
        stroke="url(#login-ribbon)"
        strokeWidth="124"
      />
      <path
        d="M681 21C384-44 104 53 164 214C201 317 476 267 477 401C477 548 225 621-91 541"
        stroke="#f2f7ff"
        strokeWidth="1.5"
        opacity=".8"
      />
      <path
        d="M680 100C383 35 133 100 187 230C228 327 510 299 510 450C510 587 232 681-75 605"
        stroke="#4e8fe5"
        strokeWidth=".8"
        opacity=".28"
      />
    </svg>
  );
}
type VariantProps = { onPreview: () => void };
export function VariantA({ onPreview }: VariantProps) {
  return (
    <div className="lp-design lp-minimal">
      <header>
        <Brand />
      </header>
      <main>
        <LoginCopy />
        <LoginAction onPreview={onPreview} />
      </main>
      <footer>
        <Modules />
      </footer>
    </div>
  );
}
export function VariantB({ onPreview }: VariantProps) {
  return (
    <div className="lp-design lp-blueprint">
      <section className="lp-blue-story">
        <Brand />
        <RibbonArt />
        <footer>
          <Modules />
        </footer>
      </section>
      <section className="lp-blue-entry">
        <div className="lp-entry-content">
          <LoginCopy />
          <LoginAction onPreview={onPreview} />
        </div>
      </section>
    </div>
  );
}
export function VariantC({ onPreview }: VariantProps) {
  return (
    <div className="lp-design lp-console">
      <header>
        <Brand />
      </header>
      <main>
        <div className="lp-console-copy" aria-hidden>
          <div className="lp-console-orbit">
            <span />
            <span />
            <span />
          </div>
          <i className="lp-console-star" />
        </div>
        <section className="lp-console-entry">
          <LoginCopy />
          <LoginAction onPreview={onPreview} />
        </section>
      </main>
      <footer>
        <Modules />
      </footer>
    </div>
  );
}
export function VariantD({ onPreview }: VariantProps) {
  return (
    <div className="lp-design lp-poster">
      <header>
        <Brand />
      </header>
      <main>
        <div className="lp-poster-copy">
          <LoginCopy />
          <LoginAction onPreview={onPreview} />
        </div>
        <div className="lp-poster-art">
          <div className="lp-poster-disc" aria-hidden>
            <span />
            <span />
          </div>
          <Modules />
        </div>
      </main>
    </div>
  );
}
export function VariantE({ onPreview }: VariantProps) {
  return (
    <div className="lp-design lp-paper">
      <header>
        <Brand />
      </header>
      <main>
        <div className="lp-paper-side" aria-hidden>
          <div className="lp-paper-cloud">
            <span />
            <span />
            <span />
            <span />
          </div>
        </div>
        <section className="lp-paper-entry">
          <span className="lp-paper-icon" aria-hidden>
            <img src="/feishu-logo.svg" width={48} height={48} alt="" />
          </span>
          <h1>登录运营工作台</h1>
          <p className="lp-intro">经营全貌，一处掌握</p>
          <LoginAction onPreview={onPreview} />
        </section>
      </main>
      <footer>
        <Modules />
      </footer>
    </div>
  );
}
const components = [VariantA, VariantB, VariantC, VariantD, VariantE];

export default function LoginPlayground() {
  useEffect(() => {
    const previousTitle = document.title;
    document.title = "登录页 Playground · 拼多多运营平台";
    return () => {
      document.title = previousTitle;
    };
  }, []);
  const [parameters, setParameters] = useSearchParams();
  const current = Math.max(
    0,
    variants.findIndex((variant) => variant.key === parameters.get("variant")),
  );
  const [device, setDevice] = useState<"desktop" | "mobile">("desktop");
  const [expanded, setExpanded] = useState(false);
  const [chosen, setChosen] = useState<string | null>(null);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  const variant = variants[current];
  const Component = components[current];
  function select(index: number) {
    setParameters(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.set("variant", variants[(index + variants.length) % variants.length].key);
        return next;
      },
      { replace: true },
    );
    setNotice("");
  }
  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input,textarea,select,[contenteditable=true]")
      )
        return;
      if (event.altKey || event.metaKey || event.ctrlKey) return;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        setParameters(
          (previous) => {
            const index = Math.max(
              0,
              variants.findIndex((item) => item.key === previous.get("variant")),
            );
            const next = new URLSearchParams(previous);
            next.set(
              "variant",
              variants[
                (index + (event.key === "ArrowLeft" ? -1 : 1) + variants.length) % variants.length
              ].key,
            );
            return next;
          },
          { replace: true },
        );
        setNotice("");
      }
      if (event.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [setParameters]);
  return (
    <div className={`login-playground${expanded ? " is-expanded" : ""}`}>
      <header className="playground-header">
        <div className="playground-identity">
          <strong>
            登录页 <span>Playground</span>
          </strong>
          <span className="playground-preview-badge">DESIGN EXPLORATION</span>
        </div>
        <span className="playground-header-note">只做视觉预览 · 等你选定后应用</span>
      </header>
      <div className="playground-workspace">
        <aside className="playground-rail">
          <div className="playground-rail-heading">
            <span>FIND YOUR DIRECTION</span>
            <h1>
              第一印象，
              <br />
              由你决定。
            </h1>
            <p>同一文案，五种蓝色布局。</p>
          </div>
          <nav aria-label="登录页设计方案">
            {variants.map((item, index) => (
              <button
                key={item.key}
                aria-pressed={current === index}
                className={`playground-option${current === index ? " is-current" : ""}`}
                onClick={() => select(index)}
              >
                <span className={`playground-thumbnail thumb-${item.tone}`} aria-hidden>
                  <i />
                  <i />
                  <i />
                </span>
                <span className="playground-option-copy">
                  <small>
                    方案 {item.key}
                    {chosen === item.key ? " · 已选" : ""}
                  </small>
                  <strong>{item.name}</strong>
                </span>
                {favorites.includes(item.key) && (
                  <HeartFilled className="playground-option-heart" aria-label="已喜欢" />
                )}
              </button>
            ))}
          </nav>
          <div className="playground-rail-footer">
            <span>用 ← → 快速切换</span>
            <p>可以选整套，也可以组合喜欢的部分。</p>
          </div>
        </aside>
        <main className="playground-main">
          <div className="playground-preview-toolbar">
            <div>
              <strong>方案 {variant.key}</strong>
              <span>{variant.description}</span>
            </div>
            <div className="playground-view-controls">
              <div className="playground-device-switch" aria-label="预览尺寸">
                <button aria-pressed={device === "desktop"} onClick={() => setDevice("desktop")}>
                  <DesktopOutlined aria-hidden />
                  <span>桌面</span>
                </button>
                <button aria-pressed={device === "mobile"} onClick={() => setDevice("mobile")}>
                  <MobileOutlined aria-hidden />
                  <span>手机</span>
                </button>
              </div>
              <button
                aria-label={expanded ? "退出放大预览" : "放大预览"}
                onClick={() => setExpanded(!expanded)}
              >
                {expanded ? <CloseOutlined /> : <ExpandOutlined />}
              </button>
            </div>
          </div>
          <div className={`playground-stage is-${device}`}>
            <div className="playground-preview-viewport" key={variant.key}>
              <Component
                onPreview={() =>
                  setNotice("这是视觉预览；选定方案后会接入现有飞书登录。正式登录仍保持三天会话。")
                }
              />
            </div>
          </div>
        </main>
      </div>
      <div className="playground-floating-switcher" aria-label="方案切换">
        <button aria-label="上一个方案" onClick={() => select(current - 1)}>
          <ArrowLeftOutlined />
        </button>
        <div className="playground-current">
          <strong>
            {variant.key}
            <span>{variant.name}</span>
          </strong>
          <small>
            {current + 1} / {variants.length}
          </small>
        </div>
        <button aria-label="下一个方案" onClick={() => select(current + 1)}>
          <ArrowRightOutlined />
        </button>
        <span className="playground-switcher-divider" />
        <button
          className="playground-favorite"
          aria-label={favorites.includes(variant.key) ? "取消喜欢当前方案" : "喜欢当前方案"}
          aria-pressed={favorites.includes(variant.key)}
          onClick={() =>
            setFavorites((previous) =>
              previous.includes(variant.key)
                ? previous.filter((key) => key !== variant.key)
                : [...previous, variant.key],
            )
          }
        >
          {favorites.includes(variant.key) ? <HeartFilled /> : <HeartOutlined />}
        </button>
        <button
          className="playground-choose"
          onClick={() => {
            setChosen(variant.key);
            setNotice(
              `已选方案 ${variant.key}「${variant.name}」。告诉我方案字母，就按这个方向完善。`,
            );
          }}
        >
          {chosen === variant.key ? <CheckOutlined /> : null}
          <span>{chosen === variant.key ? "已选这个" : "选这个"}</span>
        </button>
      </div>
      <button
        className="playground-copy"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(window.location.href);
            setNotice("已复制当前方案链接");
          } catch {
            setNotice("当前地址栏就是方案链接，可以直接复制。");
          }
        }}
      >
        <CopyOutlined aria-hidden />
        <span>复制方案链接</span>
      </button>
      {notice && (
        <div className="playground-notice" role="status">
          <span>{notice}</span>
          <button aria-label="关闭提示" onClick={() => setNotice("")}>
            <CloseOutlined />
          </button>
        </div>
      )}
    </div>
  );
}
