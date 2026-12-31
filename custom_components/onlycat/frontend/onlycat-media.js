export const LOADING_STYLE = `
  .dots { display: flex; justify-content: center; align-items: center; gap: 8px;
    padding: 20px 0; }
  .dots span { width: 10px; height: 10px; border-radius: 50%;
    background: var(--primary-color); animation: dot 1.2s ease-in-out infinite; }
  .dots span:nth-child(2) { animation-delay: 0.15s; }
  .dots span:nth-child(3) { animation-delay: 0.3s; }
  .dots span:nth-child(4) { animation-delay: 0.45s; }
  .dots.overlay { position: absolute; inset: 0; margin: auto; width: 104px;
    height: 44px; padding: 0; border-radius: 22px; background: rgba(0, 0, 0, 0.55); }
  .dots.overlay span { background: #fff; }
  .dots[hidden] { display: none; }
  @keyframes dot {
    0%, 60%, 100% { transform: none; opacity: 0.35; }
    30% { transform: translateY(-7px); opacity: 1; }
  }
  @media (prefers-reduced-motion: reduce) {
    @keyframes dot { 0%, 60%, 100% { opacity: 0.35; } 30% { opacity: 1; } }
  }
`;

/** Return the animated dots that are shown while something loads. */
export function loadingDots(label, overlay = false) {
  const dots = document.createElement("div");
  dots.className = overlay ? "dots overlay" : "dots";
  dots.setAttribute("role", "status");
  dots.setAttribute("aria-label", label);
  dots.append(...Array.from({ length: 4 }, () => document.createElement("span")));
  return dots;
}

/** Resolve an OnlyCat clip through Home Assistant and its existing video cache. */
export async function loadClip(hass, mediaId, signal) {
  const media = await hass.callWS({
    type: "media_source/resolve_media",
    media_content_id: mediaId,
  });
  signal?.throwIfAborted();
  // The gateway ignores range requests, which seeking and iOS need.
  // Load the small clips completely before handing them to the player.
  const response = await fetch(hass.hassUrl(media.url), { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.blob();
}
