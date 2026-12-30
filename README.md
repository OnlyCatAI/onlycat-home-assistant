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

## Outdoor time card

The card "OnlyCat Outdoor Time" shows how often and how long your cats were outside, per day, week, month or
year, how often they were caught with prey, and how often there was human activity at the flap. Every cat with a name in the OnlyCat app that has used the flap gets its own section.

```yaml
type: custom:onlycat-outdoor-card
period: week # day, week, month or year
show_prey: true
show_human: true
```

The card loads the events of the shown period and of the 14 days before, and keeps them. The first look at a year can
therefore take some minutes if there are many events. The numbers grow meanwhile. Afterwards only new events are loaded.

Only movements at which the chip of the cat was read count, so no strangers, hands or wind.

A cat may also use a window or another door. The flap then sees, for example, two entries in a row. The card
adds the missing exit and estimates its time from similar situations in which both ways are known: at the same
time of the year and of the day, and for a similar time. So the estimates get better the longer the flap is used. Looks through the flap narrow it down. Such times are shown as "Estimated". Trips for which the cat
never used the flap cannot be seen. After 48 hours without a sign of a cat, the time counts as "no data",
unless the flap has seen it leave and come back.

A refused cat often tries again. Tries with prey less than 30 minutes apart count as one catch, and
human activity is counted in the same way. Corrections made
in the OnlyCat app are used.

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
