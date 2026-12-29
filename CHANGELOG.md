# Changelog

## v2.2.0
### Breaking changes
- The "Last activity video" camera is removed, and with it the entity `camera.<device>_last_activity_video`. Its stream never worked: the video is a finished recording, which Home Assistant's stream feature cannot play, so the camera became unavailable after a few seconds and restarted in a loop (https://github.com/OnlyCatAI/onlycat-home-assistant/issues/240). The event videos are now in the media browser (see below), and the still of the latest event stays available as the "Last activity image" entity. Dashboards and automations using the camera must be updated.
### Changes
- Add an OnlyCat media source: the videos of the recent events of each flap can be played in full, with seeking, from the media browser, and sent to media players with `media-source://onlycat/<device_id>/<event_id>`. `media-source://onlycat/<device_id>/latest` always plays the newest finished event of a flap, for example from a dashboard button or an automation. The videos are passed through Home Assistant, so the access tokens of the events are not exposed to the browser.
- The event videos of a flap can be searched in the media browser (with Home Assistant 2026.8 or later). Their titles name human activity, contraband, unknown animals, blocked visits and events starred in the OnlyCat app, in the language of Home Assistant. Corrections of the classification made in the app are used.
- Add the dashboard card "OnlyCat Videos" (`custom:onlycat-video-card`). It plays the event videos and filters them by contraband, human activity, unknown animals, blocked visits and starred events. The integration provides the card, no dashboard resource has to be added. The card loads older videos page by page while scrolling, with the new WebSocket command `onlycat/videos`.
- The events of a flap are kept in the event store for the card and the search, and stored in `.storage` without their access tokens. The first use loads the newest 1,000 events. Older ones are only loaded when somebody scrolls that far in the card. After a restart, only new events are requested. The events OnlyCat pushes keep the list up to date, so showing or reloading the card normally sends no API requests. Stars, and corrections of the newest events, are looked up at most once an hour, and the newest 1,000 events are checked once a day.
- A played video is kept in the media folder (`My media` > `OnlyCat`), so it is downloaded from OnlyCat only once and also plays while OnlyCat is offline. Files that were not played for 30 days are deleted, except starred ones. The size is limited to 500 MB. It can be changed when reconfiguring the integration, and `0` switches this off.
- Add the dashboard card "OnlyCat Outdoor Time" (`custom:onlycat-outdoor-card`). It shows how often and how long each cat was outside, per day, week, month or year, and how often it was caught with prey. Prey and human activity at the flap are marked above the bars, and can be switched off. A way that the flap has not seen, because the cat used a window or another door, is estimated and marked as such. Only the events of the shown period and of the 14 days before are loaded, in the background, and kept in the event store. So they are requested only once, also after a restart.

## v2.1.0
### Breaking changes
- Pet tracker entity IDs change from `device_tracker.<rfid>_tracker` to `device_tracker.onlycat_<rfid>`, as IDs starting with a number cause problems. Existing trackers are renamed automatically and keep their settings and history. Automations, scripts and dashboards using the old IDs must be updated. Entity IDs you changed yourself are not touched.
### Changes
- Add a "Last flap event" sensor per flap that reports the same summary keys as the OnlyCat app: `transit`, `breach`, `peek` and `deny`, each `inward` or `outward`.
- Add a "Last visitor" sensor that names the cat of the latest event, or a localised "Unknown cat" when the flap did not recognise it.
- Unknown visitors (subevents without an `rfidCode`) are no longer dropped and appear on both new sensors.
- Peek and deny no longer move the pet tracker: looking in while outside or out while inside keeps the cat where it was. Breach now moves the cat like a transit instead of being treated as a peek.
- Pet locations follow `getRfidLastSeenByDevice`, so manual corrections made in the OnlyCat app are applied on every poll and on reconnect. A more recent manual change made in HA is kept instead of being overwritten by an older app snapshot.
- The flap event sensor exposes `summaryKey` and `unknownCat`; pet trackers expose `location_source`, `location_updated_at`, `last_action`, `last_direction` and `last_event_id`.
- `last_event_id` now updates immediately from event summaries instead of only on the next coordinator poll.
- Apply event summaries only once every frame is processed, ignore stale summaries, and load the latest summary on startup.
- `set_pet_location` and `toggle_pet_location` now also set the pet's location in the OnlyCat app (`setRfidLastSeenLocation`). Location changes pushed by OnlyCat (`rfidLastSeenUpdate`) are applied immediately; the subscription is renewed on every reconnect.
- Subscriptions are now renewed after the connection to OnlyCat is re-established. The socket's `connect` event was never delivered to the integration, so subscriptions were lost after a reconnect.
- A failed request during a poll (pet locations, errors, metrics) no longer skips the remaining fetches for that flap. Only `TimeoutError` was caught, which the API client never raises.

## v2.0.10
### Changes
- Detailed metrics now come from `getDeviceTelemetry` with `limit: 1` instead of `getDeviceTelemetryMetrics`, which is deprecated. Each poll now fetches one sample per device instead of several hours of every measure.
- The metric attributes on the device-errors sensor keep their names. They are now all taken from the device's latest telemetry sample, so a measure the device did not send in that sample is absent rather than carried over from an earlier one.
- The polling interval for error and metric sensors can now be set as low as 15 minutes (`0.25` hours), in steps of 15 minutes. Reboot logs are still requested in whole hours, so at intervals below 1 hour the error sensor stays on for up to 1 hour after a reboot.

## v2.0.8
### Changes
- Make reading eventTimestamp more robust for https://github.com/OnlyCatAI/onlycat-home-assistant/issues/198
- Cache camera preview and image based on event id (https://github.com/OnlyCatAI/onlycat-home-assistant/issues/211)
- Fix await for async call on stream.stop (https://github.com/OnlyCatAI/onlycat-home-assistant/issues/218)
- Register entity listeners only once the entity is added to hass and remove them again on removal. Fixes `hass is None` errors and failed setups with disabled entities (https://github.com/OnlyCatAI/onlycat-home-assistant/issues/114)
### Update dependencies
- Bump build and test dependencies
- Update testing to 2026.10.1

## v2.0.7
### Changes
- Use `getDeviceRebootLogs` instead of `getDeviceErrorLogs` as api changed
- Switch terminology from `account token` to `api key` as indicated by the app
- Deregister listeners on unload/reload to prevent `hass is None` errors
- Use `eventSummary` updates for event sensor to catch all events
### Breaking changes
- Due to the change to `eventSummary` the event sensor now changes state per summary subevent containing only one `RfidCode` at a time. The `RfidCodes` list still exists if a full event is received.
`RfidCode` should be  the source of truth for automations.
- The `errors` attribute on the device-errors sensor changes shape: `{deviceId, timestamp, build, cause, isError, summary, detail, message}` instead of `{time, deviceId, measureName, message}`.
### Update dependencies
- Bump hassfest validation
- Bump development dependencies
---

## v2.0.6
### Update dependencies
- Bump actions/checkout from 6.0.3 to 7.0.1 (#74)
- Bump colorlog from 6.10.1 to 6.11.0 (#73)
- Bump actions/setup-python from 6.2.0 to 7.0.0 (#72)
- Bump ruff from 0.15.17 to 0.15.22 (#71)
- Bump home-assistant/actions/hassfest (#68)
- Bump pytest from 9.1.0 to 9.1.1 (#64)
- Bump python-socketio from 5.16.2 to 5.16.3 (#61)
- Bump pytest-asyncio from 1.3.0 to 1.4.0 (#52)
### Improve device tracker and pet status reliability
- Persist device_tracker and pet status across reloads/restarts using the most recent datapoint (#167)
- Update device_trackers to in_zones (#169)
### Update schema
- Add activatedAt field to schema (#166)
- Add empty string to schema for activation sounds (#168)
---

## v2.0.5
### Update dependencies
- Bump pytest-asyncio from 1.3.0 to 1.4.0 (#142)
- Bump actions/checkout from 6.0.2 to 6.0.3 (#141)
- Bump home-assistant/actions (#146)
- Bump pytest from 9.0.3 to 9.1.0 (#148)
- Bump python-socketio from 5.16.2 to 5.16.3 (#149)
### Reduce errors on camera stream and event summaries
- Stream Validation & Bug Fixes (#137)
---

## v2.0.4
### Update to HA 2026.5.3
- Introduce release mechanism and versioning
- Update test dependencies
- Fix translations on setup screen
---

