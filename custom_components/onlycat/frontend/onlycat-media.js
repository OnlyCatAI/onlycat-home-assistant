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
