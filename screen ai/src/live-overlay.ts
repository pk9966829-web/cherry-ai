export {};

const API = "http://127.0.0.1:8001";
const layer = document.getElementById("layer");

function box(item: any, pending = false) {
  const node = document.createElement("div");
  node.className = pending ? "box pending" : "box";
  const x = Number(item.x ?? item.point?.x ?? 0);
  const y = Number(item.y ?? item.point?.y ?? 0);
  const w = Number(item.w ?? 80);
  const h = Number(item.h ?? 36);
  const scaleX = window.innerWidth / 1000;
  const scaleY = window.innerHeight / 1000;
  node.style.left = `${Math.max(0, x) * (item.point ? 1 : scaleX)}px`;
  node.style.top = `${Math.max(0, y) * (item.point ? 1 : scaleY)}px`;
  node.style.width = `${Math.max(24, w) * (item.point ? 1 : scaleX)}px`;
  node.style.height = `${Math.max(18, h) * (item.point ? 1 : scaleY)}px`;
  const label = document.createElement("span");
  label.textContent = String(item.label || item.capability || "target");
  node.appendChild(label);
  return node;
}

async function refresh() {
  if (!layer) return;
  try {
    const response = await fetch(API + "/live/overlay");
    const payload = await response.json();
    layer.replaceChildren();
    for (const item of payload.watching || []) {
      layer.appendChild(box(item));
    }
    const highlight = payload.highlight;
    if (highlight?.region) {
      layer.appendChild(box({
        label: highlight.label || "target",
        x: highlight.region.x,
        y: highlight.region.y,
        w: highlight.region.w,
        h: highlight.region.h,
        point: { x: highlight.region.x, y: highlight.region.y },
      }, true));
    } else {
      const pending = payload.pending_target;
      if (pending?.point) {
        layer.appendChild(box({ ...pending, x: pending.point.x, y: pending.point.y, w: 48, h: 48 }, true));
      }
    }
  } catch {
    layer.replaceChildren();
  }
}

void refresh();
window.setInterval(() => { void refresh(); }, 500);
