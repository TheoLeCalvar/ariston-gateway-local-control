# 05 — Installer-menu parameters (the real config channel)

This is how the app actually reads and writes settings — and the most useful
mapping for a Home Assistant integration. It was worked out by capturing the app
with the MITM proxy (docs/03) and matching the values against the **web installer
menu** (the numbered tree: `6.3.0.0 Température départ zone 1`, etc.).

## The `Menu/Par` resource

Config parameters are **not** addressed by the hex eBUS IDs (those are in docs/04
and show up inside telemetry/log bundles). They go through one resource:

```
GET  $EDC/ari/<MAC>/ar1/Menu/Par
```

carrying up to **16 parameter codes** as metrics `P1`…`P16` (STRING), e.g.
`P1 = "U_6.16.0"`. The reply returns each code with its integer value plus a
`response.code` (200 = OK).

### Code format

```
  [C_] <U|T> _ <menu-number>
   │     │        └─ the installer menu number: 6.16.0, 6.3.1.0.0, 3, 0.0 …
   │     └────────── U = user parameter (the value shown in the app)
   │                 T = technical / sensor read
   └──────────────── optional "C_" variant (returns the same value here)
```

So `U_6.16.0` is the user value of menu **6.16.0**, `T_8.4.0` a technical read of
menu **8.4.0**, `C_U_6.9.0` the `C_` variant of `U_6.9.0`.

### Scaling and values

- **Temperatures are ×10**: raw `185` = 18.5 °C, `450` = 45.0 °C, `500` = 50.0 °C.
  Confirmed by matching the capture to the installer menu.
- **Toggles are enums**: `0` = Arrêt/Désactivée, `1` = Marche; mode `3` =
  "Chauffage programmé"; `U_3` (Eté/Hiver/OFF) `1` = Hiver.
- Off (`U_3` = 5) keeps the frost protection running, according to the
  thermostat's manual.
- **`32767` (0x7FFF) is the not-available sentinel.**
- A few are plain integers (`U_6.16.5` signal strength = 70) or other units
  (`U_6.9.5.1` anti-legionella frequency: raw 28800 → 480 h, i.e. ÷60).

`custom_components/ariston_local/menu_params.json` holds the map (shared with the
tools) (menu number → label, French label, unit,
scale, enum), seeded from the capture + screenshot. Extend it as you confirm more.

## Reading parameters (Mode A)

With the gateway on the local broker (Mode A, docs/03):

```bash
# decode/explain a code
tools/menu_params.py U_6.3.1.0.0 C_U_6.9.0
tools/menu_params.py --list                 # the whole map

# read specific parameters (dry-run first, then --send)
tools/read_menu.py U_6.3.1.0.0 U_6.9.0 --cafile broker/server.crt --send

# read every mapped parameter, batched 16 per Menu/Par GET
tools/read_menu.py --all --cafile broker/server.crt --send --out menu.jsonl

# or do it by hand and enrich the reply
tools/kura_client.py get Menu/Par -m P1:STRING=U_6.9.0 --cafile broker/server.crt \
    | tools/menu_params.py --enrich
```

`read_menu.py` prints each code with its label and decoded value, e.g.:

```
    U_6.3.1.0.0    = 18.5 C    (Comfort setpoint zone 1)
    U_6.9.0        = 45.0 C    (DHW comfort setpoint)
    U_3            = Hiver      (Summer/Winter/OFF)
```

## Writing parameters (PUT Menu/Par)

A captured write settles the format. The **installer web portal** (not the main
consumer page) issues writes; a change is a PUT to the same resource:

```
PUT  $EDC/ari/<MAC>/ar1/PUT/Menu/Par
metric   <code> = <value>     (INT32 — the code is the metric NAME, value direct)
         request.id, requester.client.id
```

Note the asymmetry with reads: a GET wraps codes as `P1 = "U_3"`, but a **PUT
names the metric after the code** — `U_3 = 1`. One PUT per parameter, no
timestamp (matching the cloud). Example captured: `U_3 = 1` sets Eté/Hiver/OFF to
Hiver; the raw packet is exactly `c2b802090a03555f3310033001` plus the request
metrics, which `kura_encode.encode_payload({"U_3": ("INT32", 1)}, timestamp=False)`
reproduces byte-for-byte.

Mode `3` (Eté/Hiver/OFF) was observed to accept values **0, 1, 2, 5** (only
`1 = Hiver` is label-confirmed; set each and read the app to label the rest).

### Writing with the tool

`tools/write_menu.py` takes human values, applies the scaling, and PUTs one
parameter at a time. **It changes real settings on a real boiler**, so it is
dry-run until `--send` and confirms each write.

```bash
# preview (sends nothing): shows code, raw value, scaling
tools/write_menu.py 6.3.1.0.0=19.5 3=1

# write for real (gateway on the local broker; prompts to confirm), then read back
tools/write_menu.py 6.3.1.0.0=19.5 --cafile broker/server.crt --send --verify
```

It writes only `U_` codes, refuses `DEPLOY-V2`, and warns when a value is outside
a parameter's known settable set. The raw path is also available directly:
`kura_client.py put Menu/Par -m U_3:INT32=1 --cafile broker/server.crt`.

Treat the first real write with care and know how to revert it from the boiler
panel.

## Confirmed enum maps (from the installer capture)

Cycling each option in the installer portal and correlating the PUT value with
the `REPLY` id gives these byte-for-byte mappings:

| code | raw → label |
|---|---|
| `U_3` (Été/Hiver/OFF) | 0 = Été, 1 = Hiver, 2 = Chauffage seul, 5 = Arrêt |
| `U_0.0/0.1/0.2` (zone mode) | 0 = off (seen on zone 1, set over Zigbee), 2 = Manuel, 3 = Chauffage programmé |
| `U_0.6` (position sanitaire) | 0 = Désactivé, 1 = Temporisé, 2 = Toujours active |
| `U_6.9.2` (fonction COMFORT) | 0 = Désactivée, 1 = Temporisé, 2 = Toujours active |

## Live technical reads (`T_`)

The same capture, read while idle and during an override, pins down several live
measurements (×10, read via `T_<menu>`):

| code | observed | reading |
|---|---|---|
| `T_4.3.0` | 20.1–20.3 °C, drifting | **zone 1 room temperature** |
| `T_4.3.1` | 15.5 → **18.0** when the 18° override fired | **zone 1 active setpoint** |
| `T_8.3.0` | 50.0 °C (steady) | heating flow target |
| `T_8.3.1` | 51.9 → 51.1, cooling with the burner off | **heating flow temperature** |
| `T_8.3.2` | 40.0 → 39.3, same | **heating return temperature** |
| `T_8.4.0` | a steady 48.2–48.3 while the flow went from 40 to 50 °C | **DHW storage temperature** |
| `T_8.3.5` | 32767 | outdoor temperature: no sensor, N/A sentinel |

The menu 8 meanings are from the manuals (see below). Up to v0.17.0, `T_8.4.0` was
taken for the flow temperature. The thermostat's manual calls it "Température
ballon", and a burner run confirms it.

`T_4.3.0` + `T_4.3.1` are the room-temperature and current-target pair a per-zone
`climate` entity needs; the override's effect being visible on `T_4.3.1` confirms
the two are the live view of the same zone.

### More technical reads (identified by app correlation)

Opening specific app screens and correlating (and diffing a flame on/off capture)
pinned these:

- **`T_2.1.0`** = burner **flame** (0 off / 1 on) — confirmed by diffing a
  flame-on vs flame-off status; exposed as a `running` binary sensor.
- **`T_19.1.1`** = **Wi-Fi link quality** (raw 80); exposed as a sensor.
- **`T_8.2.9`** = **heating water pressure**, ×10 → bar (9 = 0.9 bar, 7 = 0.7
  bar, owner-confirmed against the app); exposed as a `pressure` sensor.
- **`T_4.0.2`** = **heating flow setpoint** ("température départ chauffage"), ×10,
  and **writable** — the app PUT `Menu/Par T_4.0.2=510` when set to 51 °C (note it
  writes the `T_` code, not a `U_` one). Documented; not yet exposed as an entity.

### The boiler's manual is the menu map

The installation manual of the Chaffoteaux Urbia / Serelia Green Link boilers
lists the technician menu, and its three-digit parameter numbers are the menu
codes: parameter 231 is read as `T_2.3.1`. On the author's boiler (2026-12-19),
nearly every one answered, with limits that mostly match the manual's. Raw units
differ in places:

| code | raw | meaning |
|---|---|---|
| `T_2.2.8` | 3 | boiler version |
| `T_2.4.1` | 6 | low pressure alert threshold, ×10 → 0.6 bar |
| `T_2.4.4` | 960 | heating boost time, in seconds (the manual's default is 16 min) |
| `T_4.2.0` | 1 | zone 1 temperature range: 0 = low, 1 = high |
| `T_4.2.1` | 2 | zone 1 regulation: 0 fixed flow, 1 on/off thermostat, 2 room sensor, 3 outdoor sensor, 4 both |
| `T_4.2.2` | 140 | zone 1 heating curve slope, ×100 → 1.4 |
| `T_4.2.3` | 50 | zone 1 heating curve offset, ×10 → +5 °C |
| `T_4.2.4` | 10 | zone 1 room influence, 0–20 |
| `T_4.2.5`, `T_4.2.6` | 750, 300 | zone 1 maximum and minimum flow temperature, ×10 |
| `T_4.3.4` | 0 | zone 1 heat demand (0/1) |

Menus 5 and 6 are the same for zones 2 and 3.

### The thermostat's manual: the full menu

The manual of the Chaffoteaux Expert Control thermostat has the complete technician
menu (menus 0 to 19), including solar, multizone, hybrid and heat pump systems. It
agrees with the boiler's manual and names the codes that one leaves out. These are
`T_` codes: the `U_` codes follow the user menu, which is numbered differently.
`T_6.3.0` is zone 3's room temperature, while `U_6.3.0.0` is zone 1's flow setpoint.

Read on the author's boiler on 2026-12-19, with the limits the gateway reports:

| code | raw | range | meaning |
|---|---|---|---|
| `T_2.0.0` | 450 | 400–650 | DHW setpoint, same value as `U_6.9.0` |
| `T_2.2.4` | 0 | 0–1 | automatic regulation (SRA), probably the same setting as `U_6.3.3` |
| `T_2.2.8` | 3 | 0–5 | boiler version: 0 instant, 1 separate tank with probe, 2 separate tank with thermostat, 3 micro-accumulation, 4 stratified tank, 5 tank |
| `T_2.3.7` | 3 | 0–16 | pump overrun after heating, minutes |
| `T_2.3.8` | 2 | 0–2 | pump speed: 0 low, 1 high, 2 modulating |
| `T_2.3.9` | 200 | 100–300 | temperature difference the pump aims for, ×10 → 20 °C |
| `T_2.4.0` | 4 | 3–4 | minimum heating pressure, ×10 → 0.4 bar |
| `T_2.4.2` | 12 | 9–15 | filling pressure, ×10 → 1.2 bar |
| `T_2.5.0` | 0 | 0–2 | COMFORT function, same values as `U_6.9.2` |
| `T_2.5.7` | 1 | 0–1 | anti-legionella function |
| `T_2.5.8` | 28800 | 1440–28860 | anti-legionella frequency, in minutes → 480 h |
| `T_2.5.9` | 600 | 600–700 | anti-legionella target, ×10 → 60 °C |
| `T_4.0.0`, `T_4.0.1` | 185, 155 | 100–300 | zone 1 comfort and eco setpoints, ×10 |
| `T_4.0.3` | 50 | 20–150 | zone 1 frost protection temperature, ×10 → 5 °C |
| `T_4.2.7` | 0 | 0–255 | emitters: 0–2 radiators (low, medium, high inertia), 3–5 underfloor (same), 6 proportional only |
| `T_8.2.3` | 0 | 0–255 | pump speed: 0 off, 1 low, 2 high |
| `T_8.4.4` | 450 | 400–650 | DHW storage setpoint, ×10 |
| `T_19.0.0` | 1 | 0–1 | Wi-Fi on |
| `T_19.1.0` | 8 | 0–255 | connectivity: 5 connecting to Wi-Fi, 6 Wi-Fi connected, 7 connecting to the cloud, 8 cloud connected (here, the local broker), 9 Wi-Fi fault |
| `T_19.1.2` | 2 | 0–255 | activation: 0 not provisioned, 1 not active, 2 active |

The manual lists the options of menu 19 without numbers; the ones above are their
position in the list, which fits the values read.

More codes are labelled in `menu_params.json`. Not every answer is a measurement:

- `T_8.2.0` (burner modulation), `T_8.2.6` (flue pressure switch), `T_8.3.4` (flue
  gas temperature), `T_8.1.5` (number of fillings), `T_8.5.0` (months to
  maintenance), `T_8.5.3` (DHW exchanger scaling), `T_8.5.6` (expansion vessel) and
  `T_8.7.4` (flow switch) all read 0, with the burner off. Nothing shows that this
  boiler fills them in, so a 0 in `T_8.5.6`, "to check", is not a diagnosis.
- `T_0.*` (bus devices, thermostat settings) also read 0. `T_3.0.0` copies the DHW
  setpoint, and zones 2 and 3 return defaults even when they don't exist.
- `T_4.3.2`, `T_4.3.3`, `T_4.3.5`, `T_4.4.*`, `T_8.4.1` and `T_8.4.3` aren't answered:
  they need a multizone module or a solar tank.

### A burner run, measured

On 2026-12-19 a hold raised zone 1's target from 18.5 to 22.5 °C for 5 minutes, with
the codes below read every 10 s:

| code | idle | burner on | after | meaning |
|---|---|---|---|---|
| `T_4.3.4` | 0 | 1, 2 s after the hold | 0 at once | zone 1 heat demand |
| `T_8.2.4` | 0 | 1 | 1 for 3 min | diverter valve: 1 heating |
| `T_8.2.1` | 0 | 1, before the flame | 1 for 35 s | fan on |
| `T_8.2.2` | 0 | 3282–3645 | 3275, then 0 | fan speed, already in rpm |
| `T_8.2.3` | 0 | 2, then 1 | 1 for 3 min | pump speed: 1 low, 2 high |
| `T_8.2.7` | 0 | 99, then 69 | 20 for 3 min | pump modulation, % |
| `T_8.2.8` | 0 | 140–156, mostly 154 | 0 | burner power, ×10 → 15.4 kW |
| `T_8.3.1` | 48.7 | 40.2 → 50.3 | 36.6 | heating flow |
| `T_8.3.2` | 37.3 | 26.0 → 35.3 | 37.1 | heating return |
| `T_8.4.0` | 48.3 | 48.2 | 48.2 | DHW storage |
| `T_8.7.5` | 3 | 2, then 1 | 1 | ionisation current; unit and meaning of the idle value unknown |

The 3 minutes of pump afterwards match `T_2.3.7` = 3.

### A hot water draw, measured

The same evening, with a hot tap open for about 40 s:

| code | before | during | meaning |
|---|---|---|---|
| `T_8.2.5` | 0 | **0** | DHW flow rate: in the manual, but not reported by this boiler |
| `T_8.2.4` | 0 | 0 | diverter valve: 0 is DHW |
| `T_8.2.8` | 0 | 141 → 290 | burner power, up to 29.0 kW |
| `T_8.2.2` | 0 | 3243 → 6451 | fan speed |
| `T_8.4.0` | 48.1 | down to 35.6, then slowly back up | DHW storage temperature, confirmed |
| `T_8.3.3` | 29.9 | 22.4, then up to 39.8 | DHW outlet temperature ("Température ECS" in the thermostat's manual); it didn't move in the heating run |

The manual gives this 25 kW model a maximum DHW input of 28.9 kW gross (Hs). So the
scale of `T_8.2.8` is right, and it is most likely the gas power going in, not the
heat coming out (25 kW at most).

### Never write these

Some parameters must not be changed from here. The tools and the integration refuse
to write them, whatever the prefix and even with `--yes`; reading them is fine.

| codes | what | why |
|---|---|---|
| `2.0.2` | gas type | combustion adjustment to redo |
| `2.2.0` | slow ignition | same |
| `2.3.0`–`2.3.4` | power settings | same |
| `2.2.8`, `2.2.9`, `2.4.7` | boiler version, power version, pressure detection | after-sales only, when replacing the main board |
| `2.2.6`, `2.2.7` | conventional and hybrid boiler types | describe the hardware |
| `2.4.8` | semi-automatic filling | lets water into the circuit |
| `2.6.*` | manual control of pump, fan and valve | bypasses the regulation |
| `2.7.*` | combustion test, purge, calibration | same |
| `2.8.*` | factory reset of menu 2 | erases the installation's settings |
| `2.2.3` | floor safety thermostat | protects underfloor heating |
| `4.2.0`, `4.2.5`, and the same in menus 5, 6, 14, 15 and 16 | zone temperature range and maximum flow | same |
| `3.4`, `7.1`, `7.4`, `9.6`, `9.7`, `10.1`, `11.0`, `17.6`–`17.8` | manual control and test modes of solar, multizone, hybrid and heat pump systems | bypasses the regulation |
| `3.9`, `7.9`, `9.15`, `17.17` | factory resets of the same systems | erases the installation's settings |
| `8.5.2`, `8.6.1`, `3.8.1`, `7.8.1`, `7.8.3`, `9.14.1`, `17.16.1` | maintenance and error history resets | erases what a technician needs |
| `19.0.*`, `19.2.*`, `6.16.0` | Wi-Fi settings and gateway reset | could cut the gateway off for good |

The boiler's manual asks for a combustion adjustment with a flue gas analyser after
changing `2.0.2`, `2.2.0` or `2.3.1`–`2.3.4`. It reserves `2.2.8`, `2.2.9` and `2.4.7`
for after-sales service. The other rows are blocked here as a precaution. The list is in
[`critical.py`](../custom_components/ariston_local/critical.py). It applies to
what this repository sends: another MQTT client on the broker can still write them.

### Limits and allowed values (reply body)

Besides the values in its metrics, a `Menu/Par` reply has a body (field 5001) with
one entry per code read:

```
entry (field 1) { 1:code  2:min  3:max  4:allowed values }
```

`min` and `max` are raw (so ×10 for temperatures) and left out when 0. Read-only
measurements report the full int16 range, meaning no limit. Field 4 is only there
for enums: one byte, where bit *n* set means value *n* can be written.

| code | min–max | field 4 | reading |
|---|---|---|---|
| `U_6.3.0.0` (zone 1 flow setpoint) | 300–750 | | 30–75 °C |
| `U_6.3.0.2`, `U_6.3.0.4` (zones 2, 3) | 350–820 | | 35–82 °C |
| `U_6.3.1.*` (comfort/eco) | 100–300 | | 10–30 °C |
| `U_6.9.0` (DHW comfort) | 400–650 | | 40–65 °C |
| `U_3` (season mode) | 0–5 | `0x27` | 0, 1, 2, 5: the app's four modes |
| `U_0.0` (zone mode) | 0–3 | `0x0c` | 2, 3: off (0) is reported, not accepted |
| `U_6.9.2` (COMFORT function) | 0–5 | `0x07` | 0, 1, 2 |

The min/max part is also described by
[broker-ari](https://github.com/fustom/broker-ari), a broker for Ariston water
heaters. The meaning of field 4 is inferred from the three enums above. The
integration decodes both in `limits.py`.

### Boiler statistics (menus 8.0 and 8.1)

Lifetime counters kept by the boiler, exposed as diagnostic sensors:

| code | raw | meaning |
|---|---|---|
| `T_8.0.0` | 9032 | diverter valve cycles |
| `T_8.0.1` | 5879 | pump hours |
| `T_8.0.2` | 13386 | pump cycles |
| `T_8.0.3` | 51157 | boiler powered-on hours |
| `T_8.0.4` | 4239 | fan hours |
| `T_8.0.5` | 35028 | fan cycles |
| `T_8.0.6` | 24749 | flame detections, heating |
| `T_8.0.7` | 12515 | flame detections, DHW |
| `T_8.1.0` | 3417 | burner hours, heating |
| `T_8.1.1` | 320 | burner hours, DHW |
| `T_8.1.2` | 189 | flame failures |
| `T_8.1.3` | 39892 | ignition cycles |
| `T_8.1.4` | 46 | average heating request, minutes (not exposed) |

The meanings come from the manuals, which say the screens show all but the last in
tens. The raw values here are whole hours: `T_8.0.3` went up by 6 in
6 h 27 min, and 51157 h is 5.8 years. The counts are taken as whole too.

The manual gives `8.5.4`/`8.5.5` as the main board's hardware and software
versions, but they read 0 here, so the boiler's own firmware isn't available. A
code the boiler doesn't know is left out of the reply. Asking for these as `U_`
instead of `T_` gets no reply at all.

Still unidentified (read-only, raw as captured): `T_4.8.0`=0,
`T_19.1.6`=9, `T_8.7.5` (see the burner run).

## Time program (`Func/TProg`) — read decoded

The weekly heating schedule. `GET Func/TProg` with metric `Id` (STRING) returns
the program in the body (field 5001). Observed ids: `1` (zone 1 heating —
weekday + weekend profiles, confirmed by the owner) and `7`. Structure:

```
program { 1:id  2:slot_minutes  3:profile{ 1:days  2:{1:slot,2:state} … } …  4:comfort*10  5:eco*10  6..9:0 }
```

`slot_minutes` is 15, and a transition `{slot, state}` is `slot × 15 min` →
time-of-day with `state` 1=comfort, 0=eco. `profile.1` is the **day group**:
packed day numbers, 1=Mon … 7=Sun. Decoded sample (id 1, comfort 18.5 / eco 15.5):
days `[7,6]` (weekend) → 07:00–23:00; days `[1,2,3,4,5]` (weekdays) → 06:30–08:30
+ 17:30–23:30 (owner-confirmed). Id 7 is a per-day program (Sun / Mon–Thu / Fri /
Sat).

`tprog.decode_tprog_body()` keeps the raw transitions + day groups (and derives
human windows); `tprog.build_tprog_body()` is the inverse and **reproduces the
captured id 1 and id 7 bodies byte-for-byte**, so we can construct a valid
schedule. The HA integration exposes each program as a read-only diagnostic
sensor.

**Writing is confirmed on hardware.** A `PUT Func/TProg` with a body built by
`build_tprog_body()` is accepted (`response.code 200`) and applied live — verified
with the reversible round-trip in `tools/tprog_roundtrip.py` (read → identity PUT
→ one-slot change → restore, each read back). The HA service
`ariston_local.set_time_program` exposes it: it reads the current program, applies
`comfort`/`eco` and/or `profiles` (day-group → comfort windows), and PUTs the
rebuilt body — only ever sending a body derived from one the device gave us.

## Other resources seen

Besides `Menu/Par`, the app uses: `Func/TProg` (time program, takes `Id`),
`Func/Der` (takes `Z` = zone), `Func/SpecF` (special functions), and `Stat/cWh`
(energy stats, takes `Typ`). These return their own metric bundles; map them the
same way — capture, correlate, extend.

Config/cloud resources also seen (not yet mapped into the integration):
`Cnf/Tz` (PUT `TimeZ`=Europe/Paris, `Offset`=3600 — timezone), `Cnf/Date`
(PUT `Leg`), and `weather/subscription` on the `ARICLOUD-V1` app (GET
`RefreshTime`/`Forecast` — cloud weather, not useful locally).
