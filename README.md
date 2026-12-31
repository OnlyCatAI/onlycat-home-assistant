# OnlyCat Integration for Home Assistant

HomeAssistant integration for [OnlyCat](https://www.onlycat.com/) flaps.

## Features

* 🏠 Know whether your pet is home or on the hunt using the Device Tracker
  * 🕒 Know when your pet was last seen by the device, whether it transited or not
  * 🐾 In case your pet chooses another exit, you can override the presence using the `set_pet_location` service, which also updates the location in the OnlyCat app
* 🔎 Keep track of your device and build automations with it using binary sensors for:
   * 📶 Flap connection status
   * 🕒 Flap events (including timestamps, RFID codes, trigger source, and event classification)
   * 🐭 Contraband detection
   * 🔐 Lock state
   * 👤 Human detection
   * ⚠️ Device errors
   * 🎥 Last activity image, and event videos in the media browser and on dashboards
* 🚪 Manage the active door policy manually or using automations
* 📋 View and change door policy information via sensors and the `update_device_policy` service
* 🔄 Control your flap remotely using reboot and remote unlock buttons
* Check and manage your existing device policies

Common automation ideas enabled by this integration include:

* 🚨 Switch the door policy to "Locked" for a longer time period than usual when contraband is detected
* 💦 Deter intruders by triggering a sprinkler when an unknown RFID code is detected
* 🧹 Start your robot vacuum when your pet leaves the house
* 😻 Roll out the red carpet for your pet by activating welcome lights or triggering a feeder upon arrival

## Installation
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=OnlyCatAI&repository=onlycat-home-assistant&category=integration)

1. Install [Home Assistant Community Store (HACS)](https://hacs.xyz/) if you haven't done so already.
2. Open HACS in Home Assistant
3. Click the three dots in the top right corner
4. Select "Custom repositories"
5. Add this repository URL: https://github.com/OnlyCatAI/onlycat-home-assistant
6. Set category to "Integration"
7. Click "Add"
8. Search for "OnlyCat" and install
9. Restart Home Assistant

## Configuration
[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=onlycat)

1. Go to `Settings` > `Devices & Services` > `Add Integration`
2. Search for "OnlyCat"
3. Enter your configuration:
   * **API Key**: Enable Developer Mode in the OnlyCat app under Account, open API Keys, and create a key for Home Assistant.

## Video card

The integration comes with a dashboard card for the videos of the flap events. Edit a dashboard, select
`Add card` and search for "OnlyCat Videos". The videos can be filtered by contraband, human activity,
unknown animals, blocked visits and events starred in the OnlyCat app.

All options are available in the visual editor:

| Option      | Description                                                                                                                    | Default    |
|-------------|--------------------------------------------------------------------------------------------------------------------------------|------------|
| `title`     | Title of the card                                                                                                              | `Cat flap` |
| `start`     | When the card opens: `click` (open a video only when it is clicked), `latest` (show the newest video) or `autoplay` (play it) | `latest`   |
| `height`    | Height of the list in pixels                                                                                                   | `480`      |
| `device_id` | The flap, if you have several                                                                                                  | first flap |

```yaml
type: custom:onlycat-video-card
start: autoplay
```

At first the card knows the newest 1,000 events of a flap. It loads older ones while you scroll, and keeps them.
A number like "12+" means that there can be more among the older events. Starred videos are all shown at once.
The search in the media browser covers the events the card has loaded, and the starred ones.

The "Blocked" filter looks at the 50 newest events, at all events with contraband or unknown animals, and at
all videos that were listed in the card before.

## Stored videos

A video is downloaded from OnlyCat when it is played for the first time, and then kept in the media folder of
Home Assistant. You find these files under `Media` > `My media` > `OnlyCat`, where an administrator can also delete
them. No video is downloaded before somebody plays it.

- Files that were not played for 30 days are deleted, except those of starred events.
- All files together take 500 MB at most. If they need more, the ones that were not played for the longest time are
  deleted, starred ones last.
- You can change the size with `Reconfigure` in the menu of the integration. `0` switches the storage off
  and deletes the stored files within a day.
- Like all local media, the files can be watched by every user of your Home Assistant, and backups can include them.
- With Home Assistant Container, mount a folder to `/media`. Otherwise the files are lost when the container is updated.

## Control card

Search for **OnlyCat Control** when adding a dashboard card. It shows all flaps
by default. Select individual devices in the editor to choose their order.
The card uses Home Assistant device names, including any names you have set.

Open the current transit policy to see the policies saved for that flap in the
OnlyCat app. Choosing another policy applies it immediately. For a read-only
card, turn off policy selection and leave unlocking disabled.

```yaml
type: custom:onlycat-control-card
show_video: true
show_unlock: true
confirm_unlock: true
```

| Option | Default | Purpose |
| --- | --- | --- |
| `title` | Cat flaps | Card heading |
| `devices` | All | Ordered list of Home Assistant device IDs |
| `show_policy` | true | Show the policy selector |
| `show_lock` | true | Show the reported lock state |
| `show_connectivity` | true | Show the connection status |
| `show_unlock` | false | Show the unlock button |
| `confirm_unlock` | true | Ask before pressing the unlock button |
| `compact` | false | Reduce spacing and hide the door icon |
| `show_video` | false | Show the latest playable video above the controls |
| `show_preview` | true | Use the last activity image as the preview |
| `show_time` | true | Show the last activity time on the preview |
| `autoplay` | false | Load and play muted clips as they become visible |
| `video_height` | Automatic | Optional height in pixels (100 to 1000) |

Controls require the connectivity sensor to report online. The lock sensor
does not verify that the flap is physically closed. Unlocking uses the existing
unlock button and does not request a subsequent lock. The card reads existing
Home Assistant states.

With video enabled, the preview uses the existing image entity. Home Assistant
may fetch an uncached image. Clips load only on demand unless autoplay is enabled.
Playback uses the media source and the same cache as the video card. If the
newest event is still recording, the last playable clip may be older than the
activity shown in the preview.

## Limitations

Currently, the following features of the OnlyCat app are not yet included in the Home Assistant integration:

* Creating or modifying pet profiles (i.e., labels for RFID codes)

## Contributing

Contributions are welcome! If you have ideas for new features & improvements or want to report a bug,
please open an issue or submit a pull request.

To get a local development environment up and running, follow these steps:

1. Install pip requirements via `pip install -r requirements.txt`
2. Run a HA instance:
   1. Directly by running `./scripts/develop`, or
   2. In Docker by running `docker run --volume ./config:/config --volume ./custom_components:/config/custom_components -p 8123:8123 "ghcr.io/home-assistant/home-assistant:stable"`
3. Add the integration from the HA "Devices & services" ui.
