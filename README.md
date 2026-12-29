# NS Trains for Tesserae

A [Tesserae](https://tesserae.ink) widget for Dutch trains. It shows the next departures between two
stations, or all departures from one, with disruptions and planned works on the line.

![The next trains from Utrecht to Amsterdam during a disruption](docs/route.png)

![All departures from Utrecht Centraal](docs/board.png)

*Both pictures show invented sample data.*

This is an unofficial widget. It is not made, endorsed or supported by NS.

## What it shows

- Clock times, never countdowns, so the board stays true between e-ink refreshes.
- Delays, platform changes (inverted) and cancelled trains (struck through).
- A coloured banner for trouble on your route, and a grey one for works announced in advance.
- One line each for other trouble around the departure station.
- "Disruption info unavailable" when NS could not be asked. It only says "No disruptions" when NS
  said so.

Small cells show the next train you can still catch. Labels are in English and Dutch.

## Set up

1. Install **NS Trains** in Tesserae and restart it.
2. Create an account at [apiportal.ns.nl](https://apiportal.ns.nl/) and subscribe to the Ns-App
   product.
3. Paste your primary key into the NS Trains settings in Tesserae. Tesserae stores it as a secret,
   and the widget sends it to NS only.
4. Add the widget to a dashboard and enter your stations as NS station codes, such as `UT` for
   Utrecht Centraal. The
   [list of Dutch stations on Wikipedia](https://en.wikipedia.org/wiki/Railway_stations_in_the_Netherlands)
   has every code.

To try it without a key, set the **Data** option to one of the samples. They are marked as sample
data on the panel.

To install it by hand, copy this repository to `authored/ns_trains` in Tesserae's data folder, so
that `authored/ns_trains/plugin.json` exists, and restart Tesserae.

## Options

| Option | What it does |
|---|---|
| Data | Live data from NS, or one of three samples |
| Show | Trains between two stations, or all departures from one |
| From, To | NS station codes |
| Time to station | Hides trains you can no longer catch |
| Announce works | How many days ahead to announce planned works |
| NS text language | Language to ask for in disruption texts. NS may still answer in Dutch |
| Title | Replaces the station names in the title bar |

## Good to know

- Each refresh makes three requests to NS, or two for a station board. Answers are reused for 60
  seconds. The list of station names is fetched once a month. Your NS subscription sets how many requests you may make.
- If NS cannot be reached, the last answer is shown for up to 45 minutes, marked "Old data" after 5.
- A disruption gets the banner when it affects at least two stations your direct trains pass, or a
  single station on the route. On a station board, anything that reaches the station counts.
- Other trouble is only listed when the disrupted line runs through either end of the route. NS also
  reports distant disruptions that affect through trains.
- A sleeping panel learns about a disruption at its next wake.

## Privacy and network

The server makes requests to `gateway.apiportal.ns.nl` and nowhere else. They contain your key, the
station codes and the language. The part that runs in the browser makes no requests to other sites.
The last answers from NS are kept in the widget's own data folder.

## Tests

```sh
python -m pytest
```

This needs Python 3.11 or later and pytest, but no network and no Tesserae checkout.

## Licence

Copyright (C) 2026 plinders. Licensed under the GNU Affero General Public License, version 3 or
later. See [LICENSE](LICENSE).
