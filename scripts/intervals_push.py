#!/usr/bin/env python3
"""Sube los próximos N días del plan a intervals.icu (upsert + limpieza).

- Sesiones de carrera (ez/interval/tempo/long) -> WORKOUT tipo Run con
  estructura en la sintaxis de texto de intervals (ritmos desde fitness.json).
- Fuerza -> WORKOUT tipo WeightTraining (activación en la descripción).
- Descanso -> sin evento (y borra un rp-* previo si existiera).
- Carreras -> NOTE para que no la pise un entreno.

Uso: python3 scripts/intervals_push.py [days] [--dry-run]
  env INTERVALS_API_KEY (obligatoria salvo --dry-run)
"""
import base64
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://intervals.icu/api/v1/athlete/0"
SEASON_START = datetime.date(2026, 6, 15)
DAYS = {"LUN": 0, "MAR": 1, "MIÉ": 2, "JUE": 3, "VIE": 4, "SÁB": 5, "DOM": 6}


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def fit():
    d = load(os.path.join(HERE, "fitness.json"))
    return d["zones"], d["fc_zones"]


def http(method, url, key, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Basic " + base64.b64encode(("API_KEY:" + key).encode()).decode(),
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "running-plan-sync/1.0 (github.com/alfonsomiranda/running-plan)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:600]
        print(f"HTTP {e.code} en {method} {url}\nrespuesta: {body}", file=sys.stderr)
        raise


def parse_pace_band(s):
    """'5:40-5:50' -> (340, 350) segundos"""
    a, b = s.split("-")
    def sec(x):
        m, ss = x.split(":")
        return int(m) * 60 + int(ss)
    return sec(a), sec(b)


def hr(zone):
    """Objetivo como % de FC máx (175): sintaxis de intervals.icu"""
    m = {"Z1": "60-70% HR", "Z2": "70-82% HR", "Z2_LR": "70-80% HR",
         "Z3": "82-89% HR", "Z4": "89-95% HR", "Z5": "95-100% HR"}
    return m.get(zone, "70-82% HR")


def km_of(dist):
    m = re.search(r"([\d,]+)\s*km", str(dist))
    return float(m.group(1).replace(",", ".")) if m else None


def minutes_of(dist):
    m = re.search(r"(\d+)-?(\d+)?\s*min", str(dist))
    return int(m.group(2) or m.group(1)) if m else None


def title_minutes(title):
    m = re.search(r"(\d+)['’]", str(title))
    return int(m.group(1)) if m else None


def reps_of(label):
    """'Serie: 8 × 60" cuesta' / 'Fartlek: 6 × (3'/2')' -> (8, '60"')"""
    m = re.search(r"(\d+)\s*[×x]\s*(.+)", label)
    if not m:
        return None
    reps, rest = int(m.group(1)), m.group(2)
    d = re.match(r"(\d+(?:[.,]\d+)?\s*(?:km|m|'|\"|''|”))", rest.replace("''", '"').replace("”", '"'))
    return reps, (d.group(1) if d else rest.split()[0].strip("()"))


def build_workout(day, zones, fcz):
    """day dict del plan -> (event_dict|None, es_nota)"""
    d, t = day["d"], day["type"]
    date = None  # se rellena fuera
    z2, z2lr, z1 = zones["Z2"], zones["Z2_LR"], zones["Z1"]
    if t == "rest":
        return None, False
    if t == "race":
        return {"category": "NOTE", "name": "🏁 " + day["title"],
                "description": day.get("detail", ""), "color": "red"}, True
    if t == "strength":
        steps = "\n".join(f"{s['label']}: {s['detail']}" for s in day.get("steps", []))
        return {"category": "WORKOUT", "type": "WeightTraining",
                "name": day["title"], "description": steps,
                "moving_time": 45 * 60}, False

    # ---- sesión de carrera ----
    lines = []
    dist_km = km_of(day.get("dist", "")) or 0
    zone_of = {v: k for k, v in zones.items()}
    pday = day.get("pace", "")
    zkey = zone_of.get(pday, "Z2" if t != "long" else "Z2_LR")
    pace = pday if pday in zone_of else (z2lr if t == "long" else z2)
    if t == "interval":
        main = next((s for s in day.get("steps", []) if "Serie" in s.get("label", "")
                     or "Fartlek" in s.get("label", "")), None)
        r = reps_of(main["label"]) if main else None
        zk = zone_of.get(day.get("pace", zones["Z4"]), "Z4")
        lines.append(f"- 2km {hr('Z2')} Calentamiento {z2}/km")
        if r:
            reps, rep = r
            rep = rep.replace("m", "mtr") if rep.endswith("m") and not rep.endswith("km") else rep
            lines.append(f"{reps}x\n- {rep} {hr(zk)} Serie ({pace}/km)\n- 400mtr {hr('Z1')} rec trote")
        lines.append(f"- 1.5km {hr('Z1')} Enfriamiento")
        total_min = int(dist_km * 6.2) if dist_km else 50
    elif t == "tempo":
        main = next((s for s in day.get("steps", []) if "Serie" in s.get("label", "")), None)
        r = reps_of(main["label"]) if main else None
        zk = zone_of.get(day.get("pace", zones["Z3"]), "Z3")
        lines.append(f"- 2km {hr('Z2')} Calentamiento")
        if r:
            reps, rep = r
            rep = rep.replace("m", "mtr") if rep.endswith("m") and not rep.endswith("km") else rep
            lines.append(f"{reps}x\n- {rep} {hr(zk)} Serie ({pace}/km)\n- 3m {hr('Z1')} rec")
        lines.append(f"- 1.5km {hr('Z1')} Enfriamiento")
        total_min = int(dist_km * 6.2) if dist_km else 45
    else:  # ez / long
        mins = title_minutes(day["title"]) or minutes_of(day.get("dist", "")) or int((dist_km or 6) * 6.2)
        lines.append(f"- {mins}m {hr(zkey)} {day['title']} (orientativo {pace}/km)")
        total_min = mins
    return {"category": "WORKOUT", "type": "Run", "name": day["title"],
            "description": "\n".join(lines), "moving_time": total_min * 60}, False


def main():
    days_n = 14
    args = [a for a in sys.argv[1:]]
    dry = "--dry-run" in args
    args = [a for a in args if a.isdigit()]
    if args:
        days_n = int(args[0])
    key = os.environ.get("INTERVALS_API_KEY", "").strip()
    athlete = os.environ.get("INTERVALS_ATHLETE_ID", "0").strip() or "0"
    global API
    API = f"https://intervals.icu/api/v1/athlete/{athlete}"
    print(f"auth: key de {len(key)} caracteres · athlete {athlete}")
    zones, fcz = fit()
    weeks = load(os.path.join(HERE, "weeks_full.json"))
    today = datetime.date.today()

    # índice de fechas -> día del plan
    events = []
    for offset in range(days_n):
        date = today + datetime.timedelta(days=offset)
        week_num = (date - SEASON_START).days // 7 + 1
        if not (1 <= week_num <= 45):
            continue
        w = weeks[week_num - 1]
        start = SEASON_START + datetime.timedelta(days=(week_num - 1) * 7)
        idx = (date - start).days
        day = next((d for d in w["days"] if DAYS.get(d["d"]) == idx), None)
        if not day or day["type"] == "rest":
            continue
        ev, is_note = build_workout(day, zones, fcz)
        if not ev:
            continue
        ev["start_date_local"] = f"{date}T07:00:00"
        ev["external_id"] = f"rp-{date}"
        if is_note:
            ev.pop("moving_time", None)
        events.append(ev)

    print(f"{len(events)} eventos para {days_n} días")
    for e in events:
        print(" ·", e["start_date_local"][:10], e.get("type", "NOTE"), "|", e["name"][:48])
    if dry:
        print("(dry-run: sin enviar)")
        print(json.dumps(events[:2], indent=1, ensure_ascii=False))
        return
    if not key:
        sys.exit("Falta INTERVALS_API_KEY")

    # limpieza: borrar rp-* previos del entorno (para días que pasan a descanso)
    try:
        s, e = today.isoformat(), (today + datetime.timedelta(days=days_n)).isoformat()
        old = http("GET", f"{API}/events?oldest={s}&newest={e}", key)
        stale = [{"external_id": o["external_id"]} for o in old
                 if str(o.get("external_id", "")).startswith("rp-")]
        if stale:
            http("PUT", f"{API}/events/bulk-delete", key, stale)
            print(f"borrados {len(stale)} eventos previos")
    except Exception as ex:
        print("aviso: no pude listar/borrar previos:", ex)

    res = http("POST", f"{API}/events/bulk?upsert=true", key, events)
    print(f"upsert ok: {len(res)} eventos")


if __name__ == "__main__":
    main()
