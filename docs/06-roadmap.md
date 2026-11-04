# 06 — Roadmap: override, holidays, energy

Implementation plan for the features in [`TODO.md`](../TODO.md). Each one has a
**native** path (drive a function the device already has) and an **HA-side** path
(do it with the setpoint writes we already have). Native is preferred — it shows
on the thermostat, auto-reverts on the device, and survives a Home Assistant
restart — but each native function still needs one targeted capture to map,
because we only caught them idle (see below).

## What the capture already tells us

From `mitm.jsonl`, correlating requests to replies:

| resource | request params | reply (captured) | reading |
|---|---|---|---|
| `Func/Der`   | `Z` (zone) | `response.code` only | **dérogation** = temporary override; empty = none active |
| `Func/SpecF` | — | `Mode=1, T=0` | **special function** (holiday/absence); Mode selects it, T a time/temp |
| `Stat/cWh`   | `Typ=6,20,9,21` | timestamp + **data in the body** | **energy stats**; decoded (see §3) — the values are there |

So the protocol and plumbing are done; what's missing is the *content* of these
three functions when active. One capture each (feature on, in the app, via the
MITM + `analyze_capture.py --follow`) fills that in.

A shared prerequisite: `gateway.py` currently exposes only `Menu/Par` read/write.
These features use other resources (`Func/Der`, `Func/SpecF`, `Stat/cWh`) with
their own request params (`Z`, `Typ`, …) and reply bundles, so first **expose the
generic `_request(verb, resource, metrics)`** as a public `request()` and add thin
helpers per resource. Small, low-risk refactor.

---

## 1. Temporary temperature override — DONE (native `Func/Der`)

**Confirmed format** (data in the body, field 5001), one entry per zone:

```
entry { 1: zone, 2: enable(1/0), 3: temp*10, 4: end (device time, see below) }
```

Captured write of "zone 1, 18 °C": body `0a0d 0801 1001 18b401 20a0cd83d706`
(zone=1, enable=1, temp=180, end=1793124000) — reproduced byte-for-byte. The GET
(metric `Z=<zone>`) reads it back in the same shape; the device reverts on its own
at the end time.

**End times are device time, not Unix time:** the local wall clock stored as if it
were UTC, so 17:00 in Paris is the Unix value of 17:00 UTC (`clock.py`). Measured
live on 2026-11-04, in CET, against the gateway:
- Holds end 1 to 2 minutes after their end time (97 s and 98 s after, in two timed
  runs), and the end reads back cut to the minute.
- A hold whose end time is already past is cancelled within a second.
- A hold set over Zigbee ends 3 hours after the write (timed once, and the end time
  read back on later ones).
- Holiday ended 2 min 38 s after its end time. An end time already past was accepted
  and ended 4 minutes later. Both ended at :37 of a 5-minute step, so holiday may
  only be checked every 5 minutes (two samples).

Not measured in summer time; the offset there is assumed to be 2 hours.

**Implemented** (`custom_components/ariston_local/`):
- `override.py`: build/parse the Func/Der body.
- `gateway.read_override / set_override / clear_override` (PUT carries a body now).
- `AristonOverrideCoordinator` + a **binary_sensor** per zone ("Zone N override
  active", with `target_temperature` and `until` attributes).
- HA **services** `ariston_local.set_override` (zone, temperature, duration=2h) and
  `ariston_local.clear_override` (see `services.yaml`).

Remaining: a `clear` capture to confirm enable=0 is the right disable (we infer
it).

### Climate entity — DONE (zone 1)

A per-zone `climate` entity now sits on top of the live `T_` reads confirmed in
docs/05: `current_temperature` = `T_4.3.0`, `target_temperature` = `T_4.3.1`
(which tracked the 18° override), HVAC mode = the zone mode `U_0.<zone>`
(`AUTO` = Chauffage programmé, `HEAT` = Manuel). `set_temperature` issues the
native dérogation (`Func/Der`) for a default 3 h hold that auto-reverts.
Remaining: capture zones 2/3 `T_` codes to extend `entities.CLIMATES`.

## 2. Holidays / absence mode — DONE (native `Func/SpecF`)

**Confirmed format** (data in the metrics, not a body): a PUT `Func/SpecF` with
`Mode=4` (holiday) and `T=<end>` (device time, see section 1) enables it; the
reply is `response.code 200`. Captured "until 27/10/2026" → `Mode=4,
T=1793145540` (= 23:59 local). Idle is `Mode=1, T=0` (so clear = Mode 1,
T 0). The device returns to normal on its own at the end.

**Implemented** (`custom_components/ariston_local/`):
- `gateway.read_special_function / set_holiday(end) / clear_holiday`,
- `AristonHolidayCoordinator` + a **binary_sensor** "Holiday mode" (with an
  `until` attribute),
- HA **services** `ariston_local.set_holiday` (until) and
  `ariston_local.clear_holiday`.

Remaining: only `Mode` 1 (idle) and 4 (holiday) are seen; other special-function
modes are unmapped.

## 2b. Weekly time program — read + write (native `Func/TProg`)

**Local-first, boiler-owned.** The schedule lives on the boiler and runs there
regardless of HA; the integration only reflects and edits it.

- **Read**: `AristonTProgCoordinator` polls `Func/TProg` (ids 1, 7) every 5 min
  (`TPROG_SCAN_INTERVAL`), so an edit made on the thermostat itself surfaces in
  HA. A diagnostic sensor per id exposes a legible `schedule` attribute
  (`tprog.describe_profiles`) plus the structured `profiles`.
- **Write**: `set_time_program` (service, confirmed on hardware) is
  read-modify-write — it reads the live program immediately before the PUT, so it
  never pushes a stale copy, then reads back and logs a warning if the result
  differs (a concurrent thermostat edit; the boiler's copy wins). No locking: the
  only clobber window is the ~seconds of an active HA write, self-healed by the
  next poll.
- **Edit UX**: a dependency-free weekly comfort/eco grid card in `lovelace/`
  (reads the sensor, writes via the service). HA core's native `schedule` helper
  is deliberately *not* used: an integration can't write a helper's blocks, so it
  could only work HA-owns-truth, the opposite of this design.

## 3. Energy / gas consumption (kWh + cost)

**The data is available locally and decoded.** It is NOT in the reply metrics
(which is why it looked empty at first) — it is in the KuraPayload **body**
(field 5001), a nested protobuf of repeated entries `{1: idx, 2: Typ, 3: packed
varint values}`. `tools/stat_decode.py` decodes it; `tools/stat_decode.py --mitm
mitm.jsonl` dumps every series from a capture.

A GET to `Stat/cWh` requests a `Typ` set (observed `6, 9, 20, 21`); the reply
returns, per Typ, one series per `idx`. The idx is a period granularity (by series
length): **idx=1 → 24 (hourly/today)**, **idx=4 → 13 (monthly/year)**, idx=2 → 20
(window TBC). Decoded sample (from the capture):

```
Typ= 6 idx=4 [monthly]  [0,124652,487552,727825,756030,497308,50028,5850,0,0,0,0,0]
                        sum ≈ 2 649 000  -> ~2649 kWh if Wh (winter-peaked)
Typ= 9 idx=4 [monthly]  [37963,38358,50675,56911,...]  (year-round, non-seasonal)
Typ=20 idx=4 [monthly]  [0,694,2722,3877,4025,2705,258,30,0,...]
Typ=21 idx=4 [monthly]  [197,219,272,288,230,297,120,266,211,127,50,58,127]
```

**Confirmed against the app's energy screen** (category GAZ, split Chauffage / Eau
chaude sanitaire):

| Typ | quantity | unit | check |
|---|---|---|---|
| **6**  | **Heating** (chauffage) | Wh | `idx=2` (this month) sums to **4100** = app's Oct **4.1 kWh** ✓ |
| **9**  | **DHW** (eau chaude sanitaire) | Wh | `idx=4` ≈ **456 kWh** ≈ app annual DHW ✓ |
| 20 | heating burner runtime | min? | ≈ Typ6 ÷ 188 (≈ Wh/min at modulated power) — hypothesis |
| 21 | DHW burner runtime | min? | ≈ Typ9 ÷ 188 — hypothesis |

Periods: **idx=1** hourly (today), **idx=2** daily (this month), **idx=4** monthly
(trailing ~13 months). Values are gas energy in **Wh**.

> **Corrected 2026-10-28** — the periods above were wrong; worked out by lining a
> live read up against the burner's on/off history in HA:
>
> - **idx=1** = 24 **two-hour** blocks, a rolling 48 h, newest last. Burner runs
>   at 06:32 (heating, 13 min), 08:27 (DHW, 2 min) and 10:20–10:39 (a shower,
>   11 min) landed in the last three blocks (06–08, 08–10, 10–12 h).
> - **idx=2** = recent **completed** days (20 seen), newest = **yesterday**:
>   26 Oct = 1033 Wh = that evening's single 20–22 h block; 27 Oct = 63 Wh =
>   its two small blocks (27 + 36 Wh). Today only enters it after midnight.
> - **idx=4** = 13 **completed** months, newest = last month (heating peaks in
>   the middle = winter; the current month reads 0 despite October heating).
>
> So "this month" was really "the last 20 days up to yesterday" (its sum *fell*
> at midnight as a day rolled off), and only idx=1 sees today. The lifetime
> energy totals are built from idx=1 since 0.16.0.

**Implemented** (`custom_components/ariston_local/`):
- `energy.py`: ported Stat/cWh body decoder → `{(typ, idx): [Wh]}`.
- `gateway.read_stats()` (GET `Stat/cWh`, `Typ=6,9`) + a slow `AristonStatsCoordinator`.
- 4 energy **sensors** (kWh, `device_class=energy`, `state_class=total_increasing`):
  heating/DHW this month (sum of daily idx=2) and trailing year (sum of idx=4) —
  these feed the **HA Energy dashboard**.
- **cost** stays in HA: the Energy dashboard applies the tariff; the integration
  provides kWh only (tariff-agnostic). The app's own € toggle confirms it's just a
  price multiplier.

Remaining: confirm the Typ 20/21 runtime hypothesis, and verify the `total_
increasing` reset behaviour at month/year boundaries against a long run.

### Electricity — not available on this boiler (exhaustive sweep, RESOLVED)

The TODO asked for electricity (as well as gas) consumption. It is **not reported
by this appliance** — confirmed three ways:

1. The cloud **metering export** (`MeteringExport_*.xlsx`) has only two columns,
   *Gaz Chauffage* and *Gaz Eau chaude* — no electricity — and matches our local
   Typ 6/9 month-for-month (728→727825, 756→756030, 9.86→9855, …).
2. The app only ever requests Typ **6, 9, 20, 21** (MITM capture).
3. A full `Stat/cWh` sweep of Typ 1–40 (`tools/stat_probe.py`) found data in **only
   two distinct series**, both gas:
   - **heating gas** under Typ **6** (aliased identically as Typ 1 and 30),
   - **DHW gas** under Typ **9** (aliased identically as Typ 2 and 31),
   - burner **runtime** under Typ 20/21.
   Typs 3,4,5,7,8,18,19,22–27 are accepted (rc 200) but return **no series** (empty
   on this device); 10–17, 28, 29, 32–40 are **absent** (rc 500). No non-zero
   electricity series exists anywhere.

Sweep mechanics worth keeping (the gateway is fussy about `Stat/cWh`): it ignores
a single-Typ request, drops the whole reply if any requested Typ is unknown
(**rc 500**), and `stat_probe.py` therefore probes *base (6,9) + one candidate* and
reads `response.code` (500 = absent, 200+series = found, 200+empty = not-ready).

Conclusion: the gas energy sensors already expose everything this boiler meters;
electricity is a dead end here and the TODO item is closed.

---

## Suggested order

1. **Energy** — read-only, lowest risk, high everyday value; good first capture.
2. **Temporary override** — highest control value; native `Func/Der`.
3. **Holidays** — reuses the override/service + scheduling patterns.

Each lands as: capture → extend `menu_params`/a new resource map → gateway helper →
HA entity/service → pure-Python protocol test. Keep writes behind the existing
safety rails (U_ codes only, no `DEPLOY-V2`, response.code check).
