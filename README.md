# IoT Control Gateway

Monitor เซนเซอร์และควบคุมอุปกรณ์ Zigbee ผ่าน **Matter** (local control)
FastAPI + WebSocket ฝั่งหลัง, Tailwind + Alpine.js ฝั่งหน้า (กราฟวาดเป็น SVG เอง) — ทุกไฟล์เสิร์ฟจากเครื่องเอง ไม่พึ่ง CDN
(`static/tailwind.css` commit ไว้แล้ว แก้ class ใน `templates/` หรือ `static/` แล้วรัน `make css` — ต้องมี Node)

หน้าเว็บมี 2 ภาษา (ไทย/อังกฤษ) เลือกได้ใน "ตั้งค่า" แยกตามเบราว์เซอร์: ข้อความไทยในโค้ดคือ key ส่วนคำแปลอังกฤษอยู่ที่ `static/i18n/en.js` ไฟล์เดียว
(แก้ข้อความใน `templates/` หรือ `static/` แล้วรัน `python scripts/check_i18n.py` เพื่อดูว่าคำไหนยังไม่มีคำแปล)

โครงสร้างและชื่อไฟล์อ้างอิงจาก `IoT-project.html` (Project Documentation v1.0)
ส่วนที่ยังไม่ตรงกับเอกสารมีสรุปไว้ในหัวข้อ [ส่วนที่ต่างจากเอกสาร](#ส่วนที่ต่างจากเอกสาร)

```
Zigbee devices ──► Zemismart M1 (Zigbee→Matter bridge)
                        │  Matter over IP (LAN · IPv6 · mDNS)
                        ▼
                 python-matter-server :5580
                        │
            MatterAdapter ─┐         ┌─ TuyaAdapter (fallback)
                           └► DeviceRouter ◄┘
                                 │
                        Hub (state + command lifecycle)
                        │                        │
          Recorder (deadband + heartbeat)   FastAPI (REST + WebSocket)
                        │                        │
             TimescaleDB hypertable      templates/ + static/
             + telemetry_5m rollup ─────► กราฟ SVG
```

## โครงสร้างโปรเจกต์

```
iot-control/
├── Makefile                    # single entry point ทุกคำสั่ง
├── Dockerfile                  # multi-stage, non-root, HEALTHCHECK
├── docker-compose.yml          # base: db → migrate → app  (profiles: matter, tunnel)
├── docker-compose.override.yml # dev: hot reload + mock adapter
├── docker-compose.prod.yml     # prod: read-only rootfs, limits, log rotation
├── .env.example
│
├── app/
│   ├── main.py                 # FastAPI, lifespan, middleware, WS hub, healthz/readyz
│   ├── config.py               # pydantic-settings
│   ├── db.py                   # asyncpg pool + reconnect loop
│   ├── models.py               # Device / Capability / StateEvent / Command
│   ├── hub.py                  # registry + state + command lifecycle
│   ├── telemetry.py            # Recorder: deadband, heartbeat, batched writes
│   ├── history.py              # raw ↔ rollup query selection
│   ├── routes_devices.py       # list, onoff, level, command, history, commission
│   └── adapters/
│       ├── base.py             # DeviceAdapter protocol
│       ├── matter_adapter.py   # cluster map, subscribe, device_command
│       ├── tuya_adapter.py     # DP mapping, cloud fallback
│       ├── mock_adapter.py     # bridge จำลอง สำหรับ dev ไม่ต้องมีฮาร์ดแวร์
│       └── router.py           # DeviceRouter (hybrid)
│
├── migrations/
│   ├── 001_init.sql            # extensions + helpers
│   ├── 004_telemetry.sql       # devices, telemetry          (002/003 จองไว้ให้ auth)
│   ├── 005_timescale.sql       # hypertable, CAGG — เฉพาะที่มี TimescaleDB
│   └── 006_supabase_rls.sql    # ปิด Data API ของ Supabase (RLS) — เฉพาะบน Supabase
│
├── scripts/
│   ├── migrate.py              # up / status / verify / new
│   ├── entrypoint.sh           # migrate | serve | dev | shell | psql
│   ├── healthcheck.py          # Docker HEALTHCHECK
│   ├── commission.py           # จับคู่ Hub M1
│   ├── dump_nodes.py           # dump endpoint/cluster ที่ bridge ปล่อยออกมา
│   ├── init_env.py             # make init: สุ่ม secret ลง .env
│   ├── backup.sh               # full pg_dump + retention
│   └── restore.sh              # pg_restore พร้อม timescaledb pre/post hooks
│
├── templates/                  # base.html · dashboard.html
├── static/                     # api.js · dashboard.js · manifest.json
└── ops/                        # mosquitto.conf · iot-control.service · backups/
    └── pi/
        ├── docker-compose.yml            # Pi 3B: matter-server อย่างเดียว
        ├── docker-compose.dashboard.yml  # overlay: + dashboard บน Pi, ไม่มี DB
        └── memwatch.sh                   # วัด RAM หนึ่งวัน แล้วตัดสินว่า Pi รับไหวไหม
```

## เริ่มใช้งานเร็วสุด (mock — ไม่ต้องมีฮาร์ดแวร์)

```bash
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

> `make` ไม่มีมาให้บน Windows — คำสั่ง `make ...` ในเอกสารนี้ใช้บน Linux host
> (เครื่องที่รัน matter-server / production) ถ้าอยากใช้บน Windows ติดตั้งผ่าน
> `winget install GnuWin32.Make` หรือใช้คำสั่งเต็มตามที่ Makefile เขียนไว้

เปิด <http://127.0.0.1:8000> จะเจออุปกรณ์จำลอง 6 ตัว เซนเซอร์ค่าขยับเองทุก 5 วินาที
และคำสั่งจะถูก "ทำหาย" ประมาณ 8% เพื่อให้เห็น path `pending → failed` ของจริง

> ยังไม่ต้องมี database ก็รันได้ — เว้น `DATABASE_URL` ว่างไว้ จะได้ระบบ monitor/control
> ครบทุกอย่าง แค่ไม่มีกราฟย้อนหลัง

## Deploy จริง

| คู่มือ | เมื่อไหร่ |
|---|---|
| **[DEPLOY-CLOUD.md §2.5](DEPLOY-CLOUD.md)** | **กำลังทดลอง** — Pi 3B รัน matter-server + dashboard เอง ไม่เก็บประวัติ แล้ววัด RAM ด้วย `ops/pi/memwatch.sh` ถ้ารับไหวไม่ต้องใช้ cloud |
| [DEPLOY-CLOUD.md](DEPLOY-CLOUD.md) | Pi 3B รับไม่ไหว — Pi รันแค่ matter-server, dashboard + DB อยู่บน Oracle Cloud Always Free, เชื่อมกันด้วย Tailscale |
| [DEPLOY-PI.md](DEPLOY-PI.md) | Pi 4/5 (4GB+) — ทุกอย่างอยู่ในบ้านเครื่องเดียว local-first เต็มตัว |

สองแบบใช้ compose ชุดเดียวกัน ต่างกันแค่ `.env`: `COMPOSE_PROFILES=matter` เปิด matter-server
ในเครื่อง, `APP_BIND=127.0.0.1` ซ่อน dashboard ไว้หลัง `tailscale serve`

## ขึ้น stack เต็ม

```bash
make init          # .env + สุ่ม JWT_SECRET
make up            # build → migrate → start → health
make migrate-status
```

Startup order คือ `db (healthy) → migrate (completed) → app` — แอปไม่มีทางแข่งกับ schema

> **Docker Desktop บน Windows ต้องอยู่โหมด Linux containers** (คลิกขวาไอคอน →
> Switch to Linux containers) — image ของ TimescaleDB เป็น Linux
> ส่วน `matter-server` **รันบน Windows ไม่ได้เลย** ต้องอยู่บน Linux host วง L2 เดียวกับ M1

## ต่อของจริง (Matter)

```bash
docker compose --profile matter up -d matter-server   # บน Linux box/Pi เท่านั้น
make commission code=MT:Y.K90AFN00KA0648G00
make matter-nodes                      # ดูว่า bridge ปล่อย endpoint/cluster อะไรออกมาบ้าง
```

pairing code เอามาจาก Tuya app → เลือก M1 → เมนู Matter / การควบคุมจากบุคคลที่สาม
เป็น **multi-admin** — M1 ยังอยู่ใน Tuya app ต่อได้ตามเดิม

`commission.py` ใช้ `network_only=True` เพราะ M1 อยู่บน IP network แล้ว ไม่ต้องใช้ Bluetooth

> สำรอง volume `matter-data` ไว้เสมอ — ถ้าหาย = ต้อง commission ใหม่ทั้งหมด

แล้วชี้ dashboard มาที่ matter-server:

```ini
IOT_ADAPTER=matter
MATTER_WS_URL=ws://<ip-ของ-linux-box>:5580/ws
```

## แอร์ (Toshiba Home AC Control / Carrier In The Air)

แอร์ที่ต่อ Wi-Fi ผ่านแอป Toshiba Home AC Control ต่อเข้า dashboard ได้ผ่าน cloud ของ Toshiba
แอร์ Carrier ในไทยที่มี Wi-Fi ในตัว (แอป Carrier In The Air เช่น X-Inverter Plus) ใช้ระบบเดียวกัน —
ลองล็อกอินแอป **Toshiba Home AC Control** ด้วยบัญชี Carrier ก่อน ถ้าเห็นแอร์ในแอปก็ใช้ได้

```ini
IOT_ADAPTER=matter,toshiba        # ใช้คู่กับ Matter ได้ ตัวแรกคือตัวหลัก
TOSHIBA_USERNAME=you@example.com  # บัญชีเดียวกับแอปบนมือถือ
```

รหัสผ่านไม่ต้องใส่ใน `.env` — เก็บเป็นไฟล์ secret แทน (ดู [รหัสผ่านเป็นไฟล์ secret](#รหัสผ่านเป็นไฟล์-secret)):

```bash
sudo sh scripts/set_secret.sh toshiba_password      # ถามรหัสโดยไม่แสดงบนจอ
docker restart iot-app
```

- **แอปบนมือถือและรีโมตยังใช้ได้ปกติ** — dashboard ลงทะเบียนเป็น "มือถืออีกเครื่อง" ในบัญชี
  และได้สถานะแบบ push ภายในราว 1 วินาที ไม่ว่าจะสั่งจากที่ไหน
- id ที่ลงทะเบียนและ session ที่ล็อกอินไว้เก็บใน `data/toshiba.json` (`TOSHIBA_STATE_PATH`, สิทธิ์ 600)
  รีสตาร์ตจึงไม่ต้องล็อกอินใหม่ — อย่าคัดลอกไฟล์นี้ไปให้ระบบอื่น
  (เช่น Home Assistant) ที่ใช้บัญชีเดียวกัน ไม่งั้นจะแย่งการเชื่อมต่อกันหลุดสลับไปมา
- **ต้องมีอินเทอร์เน็ต** (ขาออก 443 และ 8883 ไป Azure IoT Hub) เน็ตหลุดหรือ cloud ล่ม = สั่งแอร์ไม่ได้
  ส่วนอุปกรณ์ Matter ยังทำงานตามปกติ
- **ไม่ใช่ API ทางการ** (ไลบรารี [`toshiba-ac-community`](https://github.com/vmvelev/Toshiba-AC-control)
  แกะจากแอป) Toshiba เปลี่ยนระบบเมื่อไรอาจใช้ไม่ได้ทันที
- ใส่รหัสผ่านผิด แอปจะรอ 15 นาทีก่อนลองใหม่ เพื่อไม่ให้บัญชีโดนล็อก
- กินแรม Pi เพิ่มราว 20 MB และ thread ของ Azure SDK อีก 4 ตัว — import เฉพาะเมื่อเปิด `toshiba`
- คำสั่งแอร์รอการตอบกลับได้ **20 วินาที** (Matter ยังรอ `COMMAND_TIMEOUT` 5 วินาทีเหมือนเดิม) เพราะค่าใหม่
  ต้องวิ่งผ่าน cloud ไปแอร์แล้วกลับมาอีกรอบ ถ้าช้ากว่านั้นจะขึ้นแดงก่อน แต่ถ้าแอร์ตอบกลับมาภายใน 2 นาที
  ข้อความแดงจะถูกแทนด้วย "สั่งงานสำเร็จแล้ว" ไม่ต้องเพิ่ม `COMMAND_TIMEOUT` เอง
- **แอร์ที่หลุด** (ไฟดับ, ถอดปลั๊ก, Wi-Fi adapter ดับ) ขึ้นไอคอน Wi-Fi ขีดฆ่า — cloud ไม่แจ้งเรื่องนี้เอง
  dashboard จึงดูจาก `LastConnectionTime` ของแต่ละเครื่องตอนเชื่อมต่อ และจับเวลาข้อความที่แอร์ส่งมาหลังจากนั้น
  แอร์ที่ปกติดีติดต่อราวทุก 15 นาที เงียบเกิน `TOSHIBA_OFFLINE_MINUTES` (45) ถือว่าหลุด พอส่งอะไรมาก็กลับเป็นออนไลน์
  ดูว่าแต่ละตัวส่งอะไรมาบ้างด้วย `docker exec -it iot-app python scripts/toshiba_probe.py` (ไม่พิมพ์รหัสผ่านหรือ token)

ที่หน้าอุปกรณ์ของแอร์มี อุณหภูมิที่ตั้ง (17–30°C) โหมด ความแรงลม ทิศทางลม อุณหภูมิในห้องและนอกบ้าน
และฟีเจอร์เสริมตามที่รุ่นนั้นมี: โหมดพิเศษ (ECO, Hi POWER, คอยล์ร้อนเงียบ 1/2, Comfort)
ฟอกอากาศ (Air Pure Ion) และจำกัดกำลังไฟ (100/75/50%)
โหมดที่แอร์รุ่นนั้นไม่รองรับ (เช่น "ร้อน" ของแอร์ที่ทำความเย็นอย่างเดียว) จะไม่แสดง
ส่วน ECO, Hi POWER และคอยล์ร้อนเงียบ ใช้ได้เฉพาะโหมดเย็นกับอัตโนมัติ — สั่งตอนอยู่โหมดลดความชื้นหรือพัดลมจะถูกปฏิเสธ
กฎอัตโนมัติสั่งแอร์ได้ด้วย เช่น "22:00 ตั้งอุณหภูมิแอร์ห้องนอนเป็น 26°C" หรือ "เปิด ECO"

## รหัสผ่านเป็นไฟล์ secret

ค่าใดก็ได้ใน config เก็บเป็นไฟล์ของมันเองแทนการใส่ใน `.env` ได้ — ชื่อไฟล์คือชื่อ setting ตัวเล็ก
(`toshiba_password`, `database_url`, `session_secret`, `tuya_access_secret`) เนื้อไฟล์คือค่า

```bash
sudo sh scripts/set_secret.sh toshiba_password            # Pi: ops/pi/secrets/
sudo sh scripts/set_secret.sh database_url secrets        # stack เต็ม: ./secrets/
docker restart iot-app
```

- สคริปต์ถามค่าโดยไม่แสดงบนจอ จึงไม่ติดอยู่ใน shell history แล้วยกไฟล์ให้ user ของ container (uid 10001)
  สิทธิ์ `400` ในโฟลเดอร์ `700` — ผู้ใช้อื่นบน Pi อ่านไม่ได้ จะอ่านกลับต้องใช้ `sudo`
- container เห็นโฟลเดอร์นี้ที่ `/run/secrets` แบบอ่านอย่างเดียว ค่า**ไม่**ผ่าน environment
  จึงไม่โผล่ใน `docker inspect`, `docker compose config` และ `/proc/<pid>/environ` อย่างที่ค่าใน `.env` โผล่
- ไฟล์ secret ชนะค่าใน `.env`/environment เสมอ เมื่อย้ายแล้วให้ลบบรรทัดนั้นออกจาก `.env`
- โฟลเดอร์ `secrets/` อยู่ใน `.gitignore` แล้ว — `scripts/backup.sh` อ่าน `database_url` จากไฟล์ได้ (ต้องรันด้วย `sudo`)
- ข้อจำกัด: ใครเป็น root บน Pi ก็ยังอ่านได้ — แอปต้องส่งรหัสตัวจริงให้ Toshiba ทุกครั้งที่ล็อกอิน
  จึงเข้ารหัสแบบที่ถอดได้เฉพาะแอปไม่ได้ (กุญแจก็ต้องอยู่บนเครื่องเดียวกัน) ช่องว่างหน้า/หลังค่าจะถูกตัดทิ้ง

## Dependency และ image ถูกล็อกเวอร์ชัน

ทุกอย่างที่ติดตั้งลง Pi ถูกล็อกไว้ ไม่มีอะไรอัปเดตเองตอน build:

- **Python** — `requirements.in` คือรายการที่เขียนเอง ส่วน `requirements.txt` สร้างจากมันด้วย `make lock`
  ล็อกทุกแพ็กเกจ (รวมที่ติดมาด้วย) พร้อม hash ของไฟล์บน PyPI ตอน build ใช้ `--require-hashes`
  ไฟล์ไหน hash ไม่ตรงหรือไม่มีในรายการ pip จะไม่ยอมติดตั้ง
- **Docker image** — ทุกตัวระบุด้วย digest (`@sha256:…`) ไม่ใช่แค่ tag (`latest`, `stable` ถูกเปลี่ยนเป็นเวอร์ชันจริง)
  tag ถูกชี้ไปที่ของใหม่ได้ digest ทำไม่ได้

อัปเดต (ควรทำทุกเดือนหรือเมื่อมีข่าวช่องโหว่):

```bash
make lock      # ดึงเวอร์ชันใหม่ล่าสุดตาม requirements.in แล้วล็อกใหม่
make audit     # เช็ก CVE ของทุกแพ็กเกจที่ล็อกไว้
git diff requirements.txt                          # ดูว่าอะไรเปลี่ยน
docker buildx imagetools inspect python:3.12-slim  # digest ใหม่ของ image (แก้ใน Dockerfile / compose)
```

matter-server อย่าย้อนเวอร์ชันลง (ข้อมูล fabric อาจอ่านไม่ได้) และ backup `matter-data` ก่อนอัปทุกครั้ง

TimescaleDB อยู่บน `-pg16` เสมอ (ขึ้น PostgreSQL major ใหม่ต้องใช้ `pg_upgrade` ซึ่งเป็นงานแยก)
พอเปลี่ยน image แล้ว `make prod-up` ฐานข้อมูลเดิมยังใช้ได้ทันที แต่ต้องสั่งอัป extension ให้เป็นตัวใหม่ด้วย:

```bash
make backup        # กันไว้ก่อน
make db-upgrade    # ALTER EXTENSION timescaledb UPDATE ในทุก database (รันซ้ำได้)
```

## Config (`.env`)

| ตัวแปร | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `COMPOSE_PROFILES` | *(ว่าง)* | `matter` = รัน matter-server ในเครื่องนี้ · `tunnel` = Cloudflare Tunnel |
| `IOT_ADAPTER` | `mock` | `matter` · `tuya` · `toshiba` · `hybrid` · `mock` · หลายตัวคั่นด้วย comma เช่น `matter,toshiba` |
| `MATTER_WS_URL` | `ws://127.0.0.1:5580/ws` | endpoint ของ python-matter-server |
| `COMMAND_TIMEOUT` | `5.0` | วินาทีที่รอ state echo ก่อนถือว่าคำสั่งล้มเหลว (ขั้นต่ำ — adapter ที่ผ่าน cloud ขอรอนานกว่านี้ได้ เช่น Toshiba 20) |
| `TUYA_ACCESS_ID` / `_SECRET` / `_UID` | *(ว่าง)* | ใช้เมื่อ adapter เป็น `tuya`/`hybrid` |
| `TUYA_POLL_SECONDS` | `15` | บังคับขั้นต่ำ 10 วินาที (rate limit) |
| `TOSHIBA_USERNAME` / `_PASSWORD` | *(ว่าง)* | บัญชี Toshiba Home AC Control ใช้เมื่อ adapter มี `toshiba` · รหัสผ่านควรเก็บเป็นไฟล์ secret |
| `SECRETS_DIR` | `/run/secrets` | โฟลเดอร์ไฟล์ secret (นอก container ใช้ `./secrets` ด้วย) |
| `TOSHIBA_STATE_PATH` | `data/toshiba.json` | id ที่ dashboard ลงทะเบียนกับ cloud ของ Toshiba และ session ที่ล็อกอินไว้ |
| `TOSHIBA_OFFLINE_MINUTES` | `45` | แอร์เงียบนานเท่านี้ถือว่าหลุด (แอร์ที่ปกติติดต่อราวทุก 15 นาที) |
| `DATABASE_URL` | *(ว่าง)* | เว้นว่าง = ปิด history ทั้งหมด · พอร์ต 6543 (transaction pooler) แอปปิด prepared statement ให้เอง |
| `HISTORY_RETENTION_DAYS` | `400` | ใช้เฉพาะบน Postgres ธรรมดา · บน TimescaleDB policy ใน migration 005 เป็นคนจัดการ · `0` = ไม่ลบเลย |
| `TELEMETRY_FLUSH_SECONDS` | `2` | หน่วงก่อน INSERT เป็นชุด · ตั้งสูงขึ้นเมื่อ database อยู่ไกล |
| `RUN_MIGRATIONS` | `0` | ปกติ container `migrate` เป็นคนรัน |
| `DEVICE_LABELS_PATH` | `data/labels.json` | ชื่อ/ห้องที่ตั้งเองในหน้าเว็บ · เว้นว่าง = ปิดการเปลี่ยนชื่อ |
| `DEVICE_GROUPS_PATH` | `data/groups.json` | กลุ่มที่สร้างเองในหน้าเว็บ (เช่น "ไฟชั้นล่าง") · เว้นว่าง = ปิดการสร้างกลุ่ม (กลุ่มตามห้องยังใช้ได้) |
| `AUTOMATIONS_PATH` | `data/automations.json` | กฎอัตโนมัติ · เว้นว่าง = ปิดระบบอัตโนมัติ |
| `HOUSE_PATH` | `data/house.json` | ผังบ้านของหน้า "บ้าน 3D" และตำแหน่งอุปกรณ์บนผัง · เว้นว่าง = ใช้ผังตั้งต้น แก้ไม่ได้ วางอุปกรณ์ตามชื่อห้องอย่างเดียว |
| `TIMEZONE` | `Asia/Bangkok` | เวลาของบ้านสำหรับกฎตามเวลา — container รันเป็น UTC ถ้าไม่ตั้ง "22:30" จะกลายเป็นตี 5 ครึ่ง |
| `PUBLIC_ORIGIN` | `http://localhost:8000` | CORS |
| `ALLOWED_HOSTS` | `*` | TrustedHost (คั่นด้วย comma) — `127.0.0.1`/`localhost` ถูกเติมให้เองเพื่อ healthcheck · ถ้า `AUTH_PATH` ว่าง ค่า `*` จะถูกลดเหลือ loopback เท่านั้น (กัน DNS rebinding) |
| `APP_BIND` | `0.0.0.0` | interface ที่เปิดพอร์ต dashboard · `127.0.0.1` = เข้าได้ผ่าน proxy เท่านั้น |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | proxy ที่ยอมเชื่อ `X-Forwarded-For` (เดิม `*` = ปลอม IP ได้) |
| `AUTH_PATH` | `data/auth.json` | ที่เก็บ hash รหัสผ่าน · **เว้นว่าง = ปิดล็อกอิน** (log จะเตือนทุกครั้ง) |
| `SESSION_SECRET` | *(ว่าง)* | เว้นว่าง = สุ่มเก็บไว้ใน `AUTH_PATH` ให้เอง session ข้ามการรีสตาร์ตได้ |
| `SESSION_HOURS` | `720` | ค้างล็อกอินนานเท่าไร (30 วัน) |
| `LOGIN_ATTEMPTS` / `LOGIN_WINDOW_MINUTES` | `10` / `15` | จำกัดการเดารหัสต่อ IP |
| `LOGIN_STRANGER_ATTEMPTS` | `50` | เดารหัสผิดรวมกันทุก IP ได้เท่านี้ต่อรอบ จากเบราว์เซอร์ที่ไม่เคยล็อกอิน (เกินแล้วรอ + เตือนใน log) — เครื่องที่เคยล็อกอินแล้วไม่โดน · `0` = ปิด |
| `ALLOW_HTTP_COMMISSION` | `0` | เปิด `POST /api/devices/commission` — ปกติใช้ `make commission` |
| `WS_PING_SECONDS` | `25` | heartbeat กัน Cloudflare ตัด WS |
| `CF_TUNNEL_TOKEN` | *(ว่าง)* | `make tunnel` |

## API

| Method | Path | หมายเหตุ |
|---|---|---|
| `POST` | `/api/auth/login` | `{"password": "..."}` → ตั้ง cookie · 401 ผิด · 429 เดาถี่เกินไป |
| `POST` | `/api/auth/logout` | ยกเลิก session นี้ที่เซิร์ฟเวอร์ แล้วล้าง cookie — cookie ที่ถูกคัดลอกไปก่อนหน้าก็ใช้ไม่ได้ |
| `POST` | `/api/auth/logout-all` | ต้องล็อกอินอยู่ · ให้ทุกเครื่องหลุดรวมเครื่องนี้ โดยไม่เปลี่ยนรหัสผ่าน |
| `POST` | `/api/auth/password` | `{"current": "...", "new": "..."}` · เปลี่ยนแล้วเบราว์เซอร์อื่นหลุดทั้งหมด |
| `GET` | `/api/auth/status` | `{required, configured, authenticated}` |
| `GET` | `/healthz` | `degraded` เมื่อต่อ hub หรือ DB ไม่ได้ · ไม่ได้ล็อกอินจะเห็นแค่ `status` |
| `GET` | `/readyz` | 503 เมื่อยังไม่พร้อมรับงานจริง |
| `GET` | `/api/devices` | snapshot: devices + groups + states + pending |
| `POST` | `/api/devices/refresh` | สแกน fabric ใหม่ |
| `POST` | `/api/devices/{id}/onoff` | `{"value": true}` |
| `POST` | `/api/devices/{id}/level` | `{"value": 60, "capability": "brightness"}` |
| `POST` | `/api/devices/{id}/command` | รูปทั่วไป — ที่หน้าเว็บเรียกจริง |
| `PATCH` | `/api/devices/{id}/label` | `{"name": "โคมห้องนอน", "room": "ห้องนอน"}` · `""` = กลับไปใช้ชื่อจาก hub |
| `POST` | `/api/devices/switch` | `{"devices": ["…"], "value": false}` · เปิด/ปิดหลายตัวในคำขอเดียว Pi ส่งทีละตัวห่างกัน 150 ms |
| `GET` | `/api/groups` | กลุ่มที่สร้างเอง `{id, name, devices}` |
| `POST` | `/api/groups` | `{"name": "ไฟชั้นล่าง", "devices": ["…"]}` |
| `PATCH` | `/api/groups/{id}` | `{"name": …}` และ/หรือ `{"devices": […]}` |
| `DELETE` | `/api/groups/{id}` | ลบกลุ่ม (อุปกรณ์ไม่ได้หายไปไหน) |
| `POST` | `/api/groups/{id}/switch` | `{"value": true}` · ใช้ทางเดียวกับ `/api/devices/switch` |
| `GET` | `/api/automations` | `{enabled, rules, log, stats}` — log และจำนวนครั้งเก็บในหน่วยความจำ หายเมื่อรีสตาร์ต |
| `POST` | `/api/automations` | กฎ: `{name, trigger, conditions, actions}` ดูรูปแบบใน `app/automations.py` |
| `PATCH` | `/api/automations/{id}` | ทั้งกฎหรือบางส่วน · `{"enabled": false}` = หยุดไว้ |
| `DELETE` | `/api/automations/{id}` | ลบกฎ (รอบที่กำลังรออยู่ถูกยกเลิก) |
| `POST` | `/api/automations/{id}/run` | ทำ actions ทันที ไม่ดู trigger/เงื่อนไข — ปุ่ม "ลองสั่งเลย" |
| `GET` | `/api/house` | `{layout, custom, placements, lamps, editable, words}` — ผังเป็นเมตร ดูรูปแบบใน `app/house.py` |
| `PUT` | `/api/house/layout` | `{"layout": {"floors": […]}}` · ตรวจทั้งผังก่อนเก็บ |
| `DELETE` | `/api/house/layout` | กลับไปใช้ผังตั้งต้น (ตำแหน่งอุปกรณ์ยังอยู่) |
| `PUT` | `/api/house/placements/{id}` | `{"floor": "f1", "x": 2.1, "z": 3}` · วางอุปกรณ์เอง |
| `DELETE` | `/api/house/placements/{id}` | กลับไปวางตามชื่อห้องอัตโนมัติ |
| `PUT` | `/api/house/lamps/{floor}:{lamp}` | `{"device": "…"}` = หลอดนี้ติดตามอุปกรณ์ตัวนี้ · `{"device": null}` = ไม่ต่อกับอะไร |
| `DELETE` | `/api/house/lamps/{floor}:{lamp}` | กลับไปเดาจากชื่อห้อง |
| `GET` | `/api/devices/{id}/history` | `?capability=temperature&hours=24&points=240` |
| `POST` | `/api/devices/commission` | ปิดเป็นค่าเริ่มต้น (`ALLOW_HTTP_COMMISSION`) · ใช้ `make commission` แทน |
| `WS` | `/ws` | push: `snapshot` · `devices` · `groups` · `automations` · `automation_run` · `house` · `state` · `command` · `adapter` · `ping` |

## สิ่งที่ตั้งใจออกแบบไว้แบบนี้

**คำสั่งเป็น pending → confirmed | failed** — ไม่มีจุดไหนที่ถือว่ากดแล้วสำเร็จ
UI แสดงค่าที่สั่ง (optimistic) แต่จะยืนยันก็ต่อเมื่ออุปกรณ์ echo ค่ากลับมาเองเท่านั้น
ถ้าเงียบเกิน `COMMAND_TIMEOUT` (หรือเวลาที่ adapter ขอ เช่น Toshiba 20 วินาที) จะเด้ง toast แดงและ rollback
ค่าที่แสดง ถ้าอุปกรณ์ตอบค่านั้นกลับมาภายหลังภายใน 2 นาที จะส่ง `confirmed` ที่มี `"late": true` และ toast แดง
ถูกแทนด้วย toast สำเร็จ ส่วนกรณีที่ไม่มี echo แต่ค่าปัจจุบันตรงกับที่สั่งอยู่แล้ว (อุปกรณ์รายงานเฉพาะเมื่อค่าเปลี่ยน)
นับว่าสำเร็จ
`latency_ms` ที่ติดมากับ event `confirmed` คือ latency จริงตั้งแต่กดจนอุปกรณ์ตอบ

**Adapter เป็น seam เดียวของระบบ** ([app/adapters/base.py](app/adapters/base.py)) —
`DeviceRouter` ทำให้ Matter/Tuya อยู่ร่วมกันได้โดย API และ UI ไม่รู้เรื่องเลย
และ **backend ตัวหนึ่งล่มไม่ทำให้ทั้ง router ขึ้นว่า offline**

**Slider throttle 220 ms** ฝั่ง client — ยิงทุก pixel ที่ลากจะถล่ม Zigbee mesh จนอุปกรณ์ค้าง

**Deadband + heartbeat ก่อนเขียนลง DB** เซนเซอร์ที่รายงานทุก 30 วินาที = 2,880 แถว/วัน
ซึ่งเกือบทั้งหมดเหมือนแถวก่อนหน้า จะเขียนก็ต่อเมื่อค่าขยับเกิน deadband
(อุณหภูมิ 0.2°C, ความชื้น 1%, ความสว่าง 10% แบบสัมพัทธ์, boolean ทุกครั้งที่เปลี่ยน)
แต่บังคับเขียนอย่างน้อยทุก 5 นาที — **ช่องว่างในกราฟจึงแปลว่า "เซนเซอร์เงียบ" ไม่ใช่ "ค่านิ่ง"**

**DB ล่มไม่ทำให้คุมอุปกรณ์ไม่ได้** ส่วน control คือส่วนที่สำคัญต่อความปลอดภัย ไม่ใช่ history —
เมื่อ DB หลุด telemetry จะ buffer ไว้ใน memory (ทิ้งของเก่าสุดถ้าล้น) `/healthz` ขึ้น `degraded`,
`/history` ตอบ 503, ปุ่มกราฟหายไปจาก UI แต่ toggle/slider ยังทำงานปกติ แล้ว reconnect เองเมื่อ DB กลับมา

**HEALTHCHECK ไม่ถือว่า `degraded` = ไม่สุขภาพดี** เพราะรีสตาร์ท container ตอน DB ล่มไม่ได้แก้อะไร
มีแต่จะทำให้คนที่กำลังดูหน้าเว็บอยู่ใช้งานไม่ได้ไปด้วย

**หน้าเว็บพูดเฉพาะเรื่องที่ต้องรู้** — timestamp จะโผล่ก็ต่อเมื่อเซนเซอร์เงียบเกิน 10 นาที
(recorder heartbeat ทุก 5 นาที ดังนั้นเงียบ = ผิดปกติจริง) และ **staleness ใช้กับเซนเซอร์เท่านั้น**
หลอดไฟไม่ได้มีหน้าที่รายงานเป็นระยะ — ของพวกนี้ดูที่ `online` (Matter Reachable) แทน
สถานะระบบเหลือบรรทัดเดียวที่บอกเรื่องแย่ที่สุดที่เป็นจริงอยู่ ไม่ใช่ไฟสามดวงให้ตีความเอง
ค่าที่ไม่ใช่พระเอก (แบตเตอรี่) ลงไปเป็นตัวเล็กท้ายการ์ด

**Design system เป็น CSS custom properties ชุดเดียว** ใน [templates/base.html](templates/base.html) —
Tailwind ใช้ผ่าน arbitrary value (`bg-[var(--surface)]`) ดังนั้นเปลี่ยนธีมทั้งระบบ = แก้บล็อกเดียว
ตอนนี้เลือกยึด dark ตัวเดียวโดยตั้งใจ (แผงติดผนัง + มือถือตอนกลางคืน) ไม่ตาม `prefers-color-scheme`

**สีบนหน้าเว็บทุกจุดแปลว่าอะไรบางอย่าง ไม่ได้ทาเล่น** ([static/dashboard.js](static/dashboard.js)) —

- *ค่าเซนเซอร์เปลี่ยนสีตามค่าจริง* ผ่าน ramp ที่ interpolate ระหว่างจุดที่กำหนด
  อุณหภูมิไล่ ฟ้า→เขียว→เหลือง→แดง, ความชื้นไล่ ส้ม(แห้ง)→เขียว→ฟ้า→ม่วง(ชื้น), แบตเตอรี่ แดง→เขียว
  อ่านออกว่า "ร้อนไป" ก่อนจะทันอ่านตัวเลข ตัวเลขเดียวกันนี้ในกราฟย้อนหลังก็ใช้ ramp เดียวกัน
- *slider อุณหภูมิสีเป็น gradient เคลวินจริง* 2200K→6500K และ *slider ความสว่างไล่ไปหาสีที่หลอดเปิดอยู่จริง*
  — เลื่อนแล้วเห็นผลลัพธ์ก่อนกด
- *หลอดไฟที่เปิดอยู่จะเรืองแสงบนการ์ดตัวเอง* ด้วยสีเคลวินที่มันเปิดอยู่ และความเข้มตามความสว่าง
  ปลั๊ก/สวิตช์ทั่วไปเป็นเขียว มองปราดเดียวรู้ว่าห้องไหนเปิดอะไรอยู่

**บ้าน 3D วาดในเบราว์เซอร์ ไม่ใช่บน Pi** ([static/house3d.js](static/house3d.js)) —
Pi ส่งแค่ผังบ้านเป็น JSON ไม่กี่ KB กับสถานะผ่าน `/ws` ตัวเดิม ส่วน three.js (~170 KB หลัง gzip)
โหลดเฉพาะตอนเปิดหน้านี้ครั้งแรกแล้ว cache ถาวร หน้าอื่นไม่ดาวน์โหลดเลย
และวาดใหม่เฉพาะตอนมีอะไรเปลี่ยน (กล้องขยับ, อุปกรณ์เปลี่ยนสถานะ) ไม่ได้วาดวนตลอดเวลา
ผนังคิดเองจากขอบห้องที่ชนกัน ผังจึงเก็บแค่สี่เหลี่ยมของห้อง ประตู และคู่ห้องที่เปิดโล่งถึงกัน
อุปกรณ์ที่ไม่ได้วางเองจะไปอยู่ในห้องที่ชื่อตรงกับชื่อห้องของอุปกรณ์ ("ห้องนอนชั้นบน" → ห้องนอนชั้น 2)
แอร์/ปลั๊ก/สวิตช์/เซนเซอร์ติดผนังที่ใกล้สุดเอง ไฟที่วางชิดรั้วจะไปอยู่บนรั้ว
หลอดไฟในผังเป็นของจริงในบ้าน วาดไว้เสมอแม้ไม่มีอุปกรณ์คุม และติดเมื่ออุปกรณ์ที่ผูกไว้เปิดอยู่ —
ถ้าไม่ได้ผูกเอง หลอดจะตามอุปกรณ์ประเภทไฟที่ชื่อห้องตรงกัน (ห้องที่มีไฟตัวเดียว ทุกหลอดในห้องตามตัวนั้น)

**Migration มี checksum + advisory lock** แก้ไฟล์ที่ apply ไปแล้วจะ error ทันที
และสอง instance ที่ start พร้อมกันจะไม่ชนกัน — ไฟล์ที่ขึ้นต้นด้วย `-- migrate:no-transaction`
จะถูกแยกทีละ statement เพราะ continuous aggregate ของ TimescaleDB รันใน transaction ไม่ได้

**History ทำงานได้ทั้งบน TimescaleDB และ Postgres ธรรมดา** — แอปถามตัว database เองตอนต่อ
ไม่ได้อ่านจาก config: มี TimescaleDB ก็ใช้ hypertable + continuous aggregate 5 นาที ไม่มีก็อ่าน
raw ด้วย `date_bin()` แล้วลบของเก่าเองเป็นรอบ ทำให้ managed free tier (Supabase, Neon) ที่ไม่มี
TimescaleDB ใช้ image เดียวกันได้โดยไม่ต้องแก้อะไร — migration 005 มี `-- migrate:requires-extension`
กำกับไว้ ตัวรันจะข้ามและบันทึกว่าข้าม ถ้าวันหนึ่งย้าย dump ไปลง TimescaleDB มันจะ apply ให้เอง

## ส่วนที่ต่างจากเอกสาร

| เอกสารว่า | ของจริง | เหตุผล |
|---|---|---|
| `002_auth_audit` · `003_user_mgmt` | ยังไม่มี (จองเลขไว้) | เป็นเฟส security — และ checksum ทำให้แก้ไฟล์ที่ apply แล้วไม่ได้ จึงไม่ควรสร้างไฟล์ครึ่ง ๆ ไว้ก่อน |
| `main.py` รวม WS hub | แยกเป็น `hub.py` · `telemetry.py` · `history.py` | เอกสารไม่ได้ห้าม และ command lifecycle ยาวเกินกว่าจะยัดใน `main.py` |
| WS `{"type":"devices"}` | มีทั้ง `snapshot` และ `devices` | snapshot ส่ง devices + states + pending พร้อมกันตอนเชื่อมต่อ · `devices` ส่งเฉพาะรายชื่อเวลาเปลี่ยนชื่ออุปกรณ์ จะได้ไม่ล้าง state ที่ client ถืออยู่ |
| `device_id` = `"1:3"` | `"matter:1:3"` | DeviceRouter ต้องรู้ backend จาก id |
| auth เก็บใน migration 002/003 | เก็บเป็นไฟล์ `AUTH_PATH` | ผู้ใช้คนเดียว และล็อกอินต้องทำงานได้แม้ database ล่ม ไม่งั้นเน็ตหลุดแล้วเข้าไปปิดไฟในบ้านตัวเองไม่ได้ · เลข 002/003 ยังจองไว้ถ้าวันหนึ่งมีหลายผู้ใช้ |
| SlowAPI rate limit | จำกัดการเดารหัสในโค้ดเอง | ต้องกันเฉพาะหน้าล็อกอิน และเก็บสถานะในหน่วยความจำก็พอสำหรับผู้ใช้คนเดียว — ไม่คุ้มกับ dependency เพิ่ม |
| palette `slate-950` · `emerald-500` · `amber-500` | CSS token ชุดเดียว + ramp ตามค่าที่อ่านได้ | สีถูกผูกกับความหมาย (ค่าสูง/ต่ำ, สีหลอดไฟจริง) แทนที่จะเป็นสีคงที่ต่อ component และเปลี่ยนธีมได้จากที่เดียว |
| `rounded-lg` input · `xl` card · `2xl` modal | `2xl` card · `2xl` modal · pill สำหรับปุ่ม | ทรงโค้งชุดเดียวทั้งหน้าอ่านสงบกว่า |

## ยังไม่ได้ทำ

- **เฟส 3** — MQTT bus (Mosquitto) คั่นระหว่าง adapter กับ hub · `ops/mosquitto.conf` พร้อมแล้ว
- **เฟส 4 (security)** — ทำแล้วเท่าที่ระบบผู้ใช้คนเดียวต้องใช้: [app/auth.py](app/auth.py) ·
  [app/routes_auth.py](app/routes_auth.py) · [templates/login.html](templates/login.html) ·
  [scripts/set_password.py](scripts/set_password.py) · ด่านกั้นทุก route และ WebSocket ·
  จำกัดการเดารหัส
  ยังไม่ได้ทำ (ต้องมีเมื่อมีผู้ใช้หลายคน): 2FA · audit log · จัดการผู้ใช้ ·
  `routes_users.py` · `routes_audit.py` · migrations 002/003 · HTTP 428 gate

## หมายเหตุเรื่อง Matter bridge ของ Tuya

M1 จะ expose เฉพาะ cluster มาตรฐาน — OnOff (6), LevelControl (8), ColorControl (768),
TemperatureMeasurement (1026), RelativeHumidityMeasurement (1029) เป็นต้น
ฟังก์ชันเฉพาะรุ่นที่เห็นใน Tuya app (scene, preset, พลังงาน) จะไม่โผล่ผ่าน Matter
ถ้าจำเป็นต้องใช้ ให้ตั้ง `IOT_ADAPTER=hybrid` แล้วใส่ credential ของ Tuya —
`DeviceRouter` จะพาอุปกรณ์ที่ Matter มองไม่เห็นไปทาง Tuya Cloud ให้เอง

**ชื่ออุปกรณ์** — M1 ส่งมาแค่ชื่อที่ตัว hub รู้จัก ซึ่งมักเป็นชื่อรุ่น (`2 Gang Switch`)
ไม่ใช่ชื่อที่ตั้งไว้ใน Tuya app เพราะชื่อนั้นอยู่บน Tuya cloud ไม่ได้อยู่ในตัว hub
(`FixedLabel` ของ M1 ก็ใช้ไม่ได้ — มันใส่ค่าตัวอย่างจากสเปคมาตรง ๆ คือ
`room='bedroom 2', orientation='North', floor='2', direction='up'` เหมือนกันทุก endpoint)
Matter ไม่มีช่องทางขอชื่อนั้น จึงตั้งชื่อและกำหนดห้องเองได้จากปุ่มดินสอบนการ์ด
เก็บเป็นไฟล์ JSON (`DEVICE_LABELS_PATH`) ไม่ได้เก็บใน database — โหมด Pi-only
ที่ไม่มี DB ก็ต้องจำชื่อได้ ตั้งชื่อในแอป Tuya ใหม่ชื่อที่นี่ก็ไม่หาย

**อุปกรณ์หลายช่อง** — สวิตช์สองทางมาแบบ composed device: endpoint หนึ่งถือชื่อกับ
สถานะออนไลน์ และ `PartsList` ชี้ไปยัง endpoint ลูกที่ถือ cluster ที่กดได้จริง
ระบบไต่ขึ้นไปเอาชื่อจาก parent แล้วไล่เลข (`2 Gang Switch 1`, `2 Gang Switch 2`)

ใช้ `make matter-nodes` ดูว่า bridge ปล่อยอะไรออกมาจริง ๆ ก่อนเดา — มันพิมพ์
device type, ทุก label cluster, `PartsList` และชื่อที่หน้าเว็บจะเลือกใช้
