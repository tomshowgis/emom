"""Guided data-collection workout: the recorder walks through a plan of sets.

One primary action (the big button or Space) per phase: START -> STOP -> SAVE & NEXT.
Exercise, mount, orientation, weight, tempo and the dirty flag come from the plan,
so the only thing entered during the workout is the rep count when it differs from
the target. Plans are JSON files in tools/plans/ (the alphabetically last one is used,
or the one named in REPCOUNTER_PLAN).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from dash import Input, Output, State, ctx, dcc, html, no_update

from .exercises import MOUNTS
from .storage import list_sessions, save_session

PLANS_DIR = Path(__file__).resolve().parents[1] / "plans"
ORIENT = {"usb-up": "USB do góry", "usb-down": "USB w dół (kettlebell dnem do góry)",
          "usb-side": "USB w bok", "other": "orientacja: patrz opis"}
STATE_PL = {"idle": "rozłączony", "scanning": "szukam czujnika…", "connecting": "łączę…",
            "connected": "połączony", "error": "nie znaleziono czujnika"}
HIDDEN, SHOWN = {"display": "none"}, {"display": "flex"}
N_OUT = 17
CONNECTING_MSG = "Łączę z czujnikiem. Naciśnij START, gdy będzie połączony."

LOCK = threading.RLock()
WORK = {"plan": None, "run": "", "idx": 0, "phase": "ready", "done": set(), "log": [],
        "t0": 0.0, "stopped_at": 0.0, "saved_at": None, "last_main": 0.0, "last_try": 0.0,
        "pending": None, "gaps": (0, 0), "msg": "", "t_phase": 0.0}


def load_plan(path: Path, names: dict[str, str]) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    names = {**names, "rest": "Przerwa"}
    steps = []
    for b_i, block in enumerate(raw["blocks"]):
        orients = {s.get("orientation", block.get("orientation", "usb-up")) for s in block["sets"]}
        for s_i, s in enumerate(block["sets"]):
            ex = s["exercise"]
            steps.append({
                "n": len(steps) + 1, "block": block["name"], "block_i": b_i, "first_in_block": s_i == 0,
                "setup": block.get("setup", ""), "mount": s.get("mount", block.get("mount", "kettlebell")),
                "weight_kg": s.get("weight_kg", block.get("weight_kg")),
                "exercise": ex, "name": names.get(ex, ex), "reps": int(s.get("reps", 0)), "tempo": s.get("tempo", "normalne"),
                "orientation": s.get("orientation", block.get("orientation", "usb-up")),
                "show_orientation": len(orients) > 1, "dirty": bool(s.get("dirty", False)), "cue": s.get("cue", ""),
                "rest_s": int(s.get("rest_s", block.get("rest_s", raw.get("rest_s", 75)))),
            })
    unknown = sorted({s["exercise"] for s in steps if s["exercise"] not in names})
    bad_mounts = sorted({s["mount"] for s in steps if s["mount"] not in dict(MOUNTS)})
    # mode "sets": START / STOP / SAVE per set with a rest timer.
    # mode "emom": every step is one slot of slot_s seconds; slots start by themselves, the whole
    # slot (work + rest) is recorded and saved automatically with the planned reps unless changed.
    return {"id": raw["id"], "name": raw.get("name", raw["id"]), "steps": steps,
            "mode": raw.get("mode", "sets"), "slot_s": float(raw.get("slot_s", 60)), "prep_s": float(raw.get("prep_s", 10)),
            "unknown": unknown, "bad_mounts": bad_mounts, "path": str(path)}


def _new_run() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H%M%S")


def _next_idx(after: int) -> int | None:
    """Index of the next step not done yet, searching forward from `after` and wrapping."""
    steps = WORK["plan"]["steps"]
    for k in range(1, len(steps) + 1):
        i = (after + k) % len(steps)
        if steps[i]["n"] not in WORK["done"]:
            return i
    return None


def init_work(names: dict[str, str]) -> None:
    # default: alphabetically last plan; files starting with "_" are test plans, used only when
    # named in REPCOUNTER_PLAN (file name without .json, or a path)
    files = sorted(f for f in PLANS_DIR.glob("*.json") if not f.name.startswith("_"))
    sel = os.environ.get("REPCOUNTER_PLAN")
    if sel:
        cand = [Path(sel), PLANS_DIR / sel, PLANS_DIR / f"{sel}.json"]
        files = [c for c in cand if c.is_file()][:1]
    if not files:
        return
    plan = load_plan(files[-1], names)
    runs: dict[str, dict] = {}
    for m in list_sessions():
        if m.get("plan_id") == plan["id"] and m.get("plan_run"):
            r = runs.setdefault(m["plan_run"], {"done": set(), "log": []})
            r["done"].add(int(m["plan_step"]))
            r["log"].append(int(m.get("true_reps") or 0))
    WORK["plan"] = plan
    if runs:  # resume the latest run (run ids are sortable timestamps)
        run = max(runs)
        WORK.update(run=run, done=runs[run]["done"], log=runs[run]["log"])
    else:
        WORK.update(run=_new_run(), done=set(), log=[])
    WORK["idx"] = -1
    nxt = _next_idx(-1)
    WORK.update(idx=nxt if nxt is not None else 0, phase="ready" if nxt is not None else "finished")


def _fmt(sec: float) -> str:
    sec = int(max(0, sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _sets_pl(n: int) -> str:
    if n == 1:
        return "1 seria"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} serie"
    return f"{n} serii"


def _step_line(st: dict) -> str:
    w = f"{st['weight_kg']:g} kg · " if st.get("weight_kg") else ""
    if st["exercise"] == "rest":
        return "odpoczynek"
    reps = f"{st['reps']} powt." if st["reps"] else "na czas"
    tempo = "" if st["tempo"] == "normalne" else f" · tempo {st['tempo']}"
    return f"{w}{reps}{tempo}" + (" · BRUDNA" if st["dirty"] else "")


def _save_step(plan: dict, st: dict, reps: int, notes: str, samples: list, gaps: tuple, stream, extra: dict | None = None) -> None:
    gn, gms = gaps
    meta = {
        "exercise_id": st["exercise"], "exercise_name": st["name"], "mount": st["mount"],
        "true_reps": int(reps), "target_reps": st["reps"], "tempo": st["tempo"],
        "notes": " ".join(x for x in (st["cue"], (notes or "").strip()) if x), "orientation": st["orientation"],
        "dirty": st["dirty"], "weight_kg": st.get("weight_kg"),
        "plan_id": plan["id"], "plan_run": WORK["run"], "plan_step": st["n"], "plan_block": st["block"],
        "device": "EMOM-REP", "rssi": stream.rssi, "vbat_mv": stream.status.vbat_mv if stream.status else None,
        "gap_count": gn, "time_gaps_ms": gms, "gaps": gms > 500,
        "rate_hz": stream.status.rate_hz if stream.status else None, "dropped_frames": stream.dropped_frames,
        "firmware": "stream v1", "person": "TS",
    }
    meta.update(extra or {})
    save_session(samples, meta)
    WORK["done"].add(st["n"])
    WORK["log"].append(int(reps))


def workout_tab() -> dcc.Tab:
    return dcc.Tab(label="Trening", value="work", children=[
        html.Div(id="w-panel", className="w-panel phase-ready", children=[
            html.Div(className="w-top", children=[
                html.Span(id="w-progress"), html.Progress(id="w-bar", value="0", max="1"), html.Span(id="w-block")]),
            html.Div(id="w-setup", className="w-setup"),
            html.Div(id="w-title", className="w-title"),
            html.Div(id="w-details", className="w-details"),
            html.Div(id="w-cue", className="w-cue"),
            html.Button(id="w-main", className="w-main", n_clicks=0),
            html.Div(id="w-status", className="w-status"),
            html.Div(id="w-form", className="w-form", style=HIDDEN, children=[
                html.Span("Powtórzeń:"),
                html.Button("−", id="w-minus", className="w-step", n_clicks=0),
                dcc.Input(id="w-reps", type="number", min=0, step=1, className="w-reps"),
                html.Button("+", id="w-plus", className="w-step", n_clicks=0),
                dcc.Input(id="w-notes", type="text", placeholder="uwagi (opcjonalnie)", className="w-notes"),
                html.Button("Odrzuć i powtórz serię", id="w-discard", className="w-small", n_clicks=0),
            ]),
            html.Div(id="w-msg", className="w-msg"),
            html.Div(id="w-next", className="w-next"),
            dcc.Store(id="w-target"),
            html.Div(className="w-nav", children=[
                html.Button("◀ poprzednia", id="w-prev", className="w-small", n_clicks=0),
                html.Button("pomiń ▶", id="w-skip", className="w-small", n_clicks=0),
                html.Button("Zacznij plan od nowa", id="w-restart", className="w-small", n_clicks=0),
                html.Span("Spacja: start / stop / zapisz · strzałki ↑↓: liczba powtórzeń · Enter: zapisz"),
            ]),
        ]),
    ])


def register(app, stream, exercises: list[tuple[str, str]], rec: dict) -> None:
    names = dict(exercises)
    init_work(names)

    @app.callback(
        Output("w-panel", "className"), Output("w-progress", "children"), Output("w-bar", "value"), Output("w-bar", "max"),
        Output("w-block", "children"), Output("w-setup", "children"), Output("w-setup", "className"),
        Output("w-title", "children"), Output("w-details", "children"), Output("w-cue", "children"),
        Output("w-main", "children"), Output("w-status", "children"), Output("w-form", "style"),
        Output("w-msg", "children"), Output("w-next", "children"), Output("w-target", "data"),
        Output("w-reps", "value", allow_duplicate=True),
        Input("tick", "n_intervals"), State("tabs", "value"), State("w-reps", "value"), State("w-notes", "value"),
        prevent_initial_call=True)
    def w_view(_n, tab, reps_now, notes_now):
        if tab != "work":
            return (no_update,) * N_OUT
        with LOCK:
            plan = WORK["plan"]
            if plan is None:
                return ("w-panel phase-finished", "", "0", "1", "", "", "w-setup", "Brak planu",
                        f"Dodaj plik JSON do {PLANS_DIR}", "", "—", "", HIDDEN, "", "", None, no_update)
            steps, now = plan["steps"], time.time()
            total, done = len(steps), WORK["done"]
            # keep the sensor connected unless the user pressed "Rozłącz"
            if stream.state in ("idle", "error") and stream.wants_connection and not rec["active"] and now - WORK["last_try"] > 8:
                WORK["last_try"] = now
                stream.connect()
            connected = stream.state == "connected"
            if connected and WORK["msg"].startswith(CONNECTING_MSG[:10]):
                WORK["msg"] = ""
            if WORK["phase"] == "recording" and not connected:
                WORK.update(phase="review", pending=stream.snapshot(), gaps=stream.gap_stats(), stopped_at=now,
                            msg="⚠ Czujnik rozłączył się w trakcie serii. Odrzuć i powtórz serię.")
            emom = plan["mode"] == "emom"
            reps_out = no_update
            if emom:
                slot, prep = plan["slot_s"], plan["prep_s"]
                if WORK["phase"] in ("prep", "run") and not connected:
                    stream.clear()
                    WORK.update(phase="paused", msg="⚠ Czujnik rozłączył się. Ta minuta nie została zapisana. Spacja wznawia ją od początku.")
                if WORK["phase"] == "prep" and now - WORK["t_phase"] >= prep:
                    stream.clear()                               # the slot starts with an empty buffer
                    WORK.update(phase="run", t_phase=WORK["t_phase"] + prep, msg="")
                    reps_out = steps[WORK["idx"]]["reps"]
                if WORK["phase"] == "run" and now - WORK["t_phase"] >= slot:
                    cur = steps[WORK["idx"]]
                    gaps = stream.gap_stats()
                    samples = stream.drain()                     # streaming continues into the next slot
                    reps = cur["reps"] if reps_now is None else int(reps_now)
                    if cur["exercise"] == "rest":
                        reps = 0
                    if len(samples) > 10:
                        _save_step(plan, cur, reps, notes_now, samples, gaps, stream,
                                   {"plan_mode": "emom", "slot_s": slot, "includes_rest": True})
                        WORK["msg"] = f"⚠ Luki w danych {gaps[1] / 1000:.1f} s w minucie {cur['n']}." if gaps[1] > 500 else ""
                    else:
                        WORK["msg"] = f"⚠ Brak danych z minuty {cur['n']}, nie zapisano."
                    nxt = WORK["idx"] + 1 if WORK["idx"] + 1 < total and steps[WORK["idx"] + 1]["n"] not in done else _next_idx(WORK["idx"])
                    if nxt is None:
                        stream.stop_stream()
                        WORK.update(phase="finished")
                    else:
                        WORK.update(idx=nxt, t_phase=WORK["t_phase"] + slot)
                        reps_out = steps[nxt]["reps"]
            phase, st = WORK["phase"], steps[WORK["idx"]]
            unit = "Minuta" if emom else "Seria"
            progress = f"{unit} {st['n']} / {total} · zrobione {len(done)}"
            block = st["block"]
            warn = ""
            if plan["unknown"] or plan["bad_mounts"]:
                warn = f"⚠ Plan: nieznane ćwiczenia {plan['unknown']} mocowania {plan['bad_mounts']}. "

            if phase == "finished":
                return ("w-panel phase-finished", f"Zrobione {len(done)} / {total}", str(len(done)), str(total), plan["name"],
                        "", "w-setup", "Trening ukończony", f"{_sets_pl(len(WORK['log']))} · {sum(WORK['log'])} powtórzeń",
                        "Odłącz akumulator czujnika albo podłącz go do ładowania.", "Koniec", "", HIDDEN, warn + WORK["msg"], "", None,
                        no_update)

            if emom:
                cue = st["cue"]
                if st["show_orientation"]:
                    cue = f"{ORIENT.get(st['orientation'], st['orientation'])}. {cue}".strip()
                nxt_i = WORK["idx"] + 1 if WORK["idx"] + 1 < total else None
                n2 = steps[nxt_i] if nxt_i is not None else None
                nxt = f"Następna minuta: {n2['name']} · {_step_line(n2)}" if n2 else "To ostatnia minuta."
                setup, setup_cls = st["setup"], "w-setup"
                if phase in ("ready", "prep", "paused") and st["first_in_block"]:
                    setup, setup_cls = "ZMIANA: " + st["setup"], "w-setup change"
                elif phase == "run" and n2 and n2["block_i"] != st["block_i"]:
                    setup, setup_cls = "PO TEJ MINUCIE: " + n2["setup"], "w-setup change"
                cls, form = f"w-panel mode-emom phase-{phase}", HIDDEN
                if phase == "ready":
                    label = "▶ START TRENINGU"
                    status = "Gotowe" if connected else f"⚠ Czujnik: {STATE_PL.get(stream.state, stream.state)}"
                    if not connected:
                        cls += " disconnected"
                elif phase == "prep":
                    rem = plan["prep_s"] - (now - WORK["t_phase"])
                    label, status = "⏸ PAUZA", f"Start za {max(1, math.ceil(rem))}"
                    if rem <= 3:
                        cls += f" c{max(1, math.ceil(rem))}"
                elif phase == "run":
                    rem = plan["slot_s"] - (now - WORK["t_phase"])
                    label, status, form = "⏸ PAUZA", _fmt(math.ceil(rem)), SHOWN
                    cls += f" step-{st['n']}"
                    if rem <= 3:
                        cls += f" c{max(1, math.ceil(rem))}"
                    elif rem <= 10:
                        cls += " ten"
                    gn, gms = stream.gap_stats()
                    if gms > 300:
                        warn += f"⚠ LUKI {gms / 1000:.1f} s. "
                else:  # paused
                    label, status = "▶ WZNÓW", "Pauza"
                return (cls, progress, str(len(done)), str(total), st["block"], setup, setup_cls, st["name"], _step_line(st), cue,
                        label, status, form, warn + WORK["msg"], nxt, st["reps"], reps_out)

            cue = st["cue"]
            if st["show_orientation"]:
                cue = f"{ORIENT.get(st['orientation'], st['orientation'])}. {cue}".strip()
            setup_cls = "w-setup"
            setup = st["setup"]
            if st["first_in_block"] and st["n"] not in done and phase == "ready":
                setup_cls, setup = "w-setup change", "ZMIANA: " + st["setup"]
            cls = f"w-panel phase-{phase}"
            form = HIDDEN
            if phase == "ready":
                label = "▶ START"
                if not connected:
                    status = f"⚠ Czujnik: {STATE_PL.get(stream.state, stream.state)}"
                    cls += " disconnected"
                elif WORK["saved_at"]:
                    rest = now - WORK["saved_at"]
                    over = rest >= st["rest_s"]
                    status = f"Przerwa {_fmt(rest)} / {_fmt(st['rest_s'])}" + (" · zaczynaj" if over else "")
                    if over:
                        cls += " rest-over"
                else:
                    status = "Czujnik połączony. Gotowe."
            elif phase == "recording":
                label = "■ STOP"
                gn, gms = stream.gap_stats()
                gap = f" · ⚠ LUKI {gms / 1000:.1f} s" if gms > 300 else ""
                status = f"● NAGRYWAM {_fmt(now - WORK['t0'])}{gap}"
            else:  # review
                label = "✔ ZAPISZ I DALEJ"
                pend = WORK["pending"] or []
                dur = (pend[-1].t_ms - pend[0].t_ms) / 1000 if len(pend) > 1 else 0
                status = f"Nagrano {dur:.0f} s. Ile było powtórzeń?"
                form = SHOWN
            nxt_i = _next_idx(WORK["idx"])
            nxt = ""
            if nxt_i is not None and nxt_i != WORK["idx"]:
                n2 = steps[nxt_i]
                change = " · ZMIANA MOCOWANIA" if n2["block_i"] != st["block_i"] else ""
                nxt = f"Następna: {n2['name']} · {_step_line(n2)}{change}"
            return (cls, progress, str(len(done)), str(total), block, setup, setup_cls, st["name"], _step_line(st), cue,
                    label, status, form, warn + WORK["msg"], nxt, st["reps"], no_update)

    # +/- run in the browser: no round trip, so quick presses are never lost
    app.clientside_callback(
        """
        function(minus, plus, value, target) {
            const t = dash_clientside.callback_context.triggered;
            if (!t || !t.length) { return dash_clientside.no_update; }
            const id = t[0].prop_id.split('.')[0];
            let base = (value === null || value === undefined || value === '') ? (target || 0) : Number(value);
            return Math.max(0, base + (id === 'w-plus' ? 1 : -1));
        }
        """,
        Output("w-reps", "value", allow_duplicate=True),
        Input("w-minus", "n_clicks"), Input("w-plus", "n_clicks"),
        State("w-reps", "value"), State("w-target", "data"), prevent_initial_call=True)

    @app.callback(
        Output("w-reps", "value"), Output("w-notes", "value"),
        Input("w-main", "n_clicks"), Input("w-discard", "n_clicks"),
        Input("w-prev", "n_clicks"), Input("w-skip", "n_clicks"), Input("w-restart", "n_clicks"),
        State("w-reps", "value"), State("w-notes", "value"), prevent_initial_call=True)
    def w_buttons(_m, _d, _pv, _sk, _rs, reps, notes):
        trig, now = ctx.triggered_id, time.time()
        nothing = (no_update, no_update)
        with LOCK:
            plan = WORK["plan"]
            if plan is None:
                return nothing
            steps, phase = plan["steps"], WORK["phase"]
            st = steps[WORK["idx"]]

            if trig == "w-main" and plan["mode"] == "emom":
                if now - WORK["last_main"] < 1.0:
                    return nothing
                if phase in ("ready", "paused"):
                    if rec["active"]:
                        WORK["msg"] = "Trwa nagrywanie w zakładce Nagrywanie. Zatrzymaj je najpierw."
                        return nothing
                    if stream.state != "connected":
                        stream.connect()
                        WORK.update(last_try=now, msg=CONNECTING_MSG)
                        return nothing
                    stream.clear()
                    stream.start_stream()
                    WORK.update(phase="prep", t_phase=now, last_main=now, msg="")
                    return st["reps"], ""
                if phase in ("prep", "run"):
                    stream.stop_stream()
                    stream.clear()
                    WORK.update(phase="paused", last_main=now,
                                msg="Pauza. Bieżąca minuta nie została zapisana, Spacja wznawia ją od początku.")
                    return nothing
                return nothing

            if trig == "w-main":
                if now - WORK["last_main"] < 1.0:      # double press / key repeat guard
                    return nothing
                if phase == "ready":
                    if rec["active"]:
                        WORK["msg"] = "Trwa nagrywanie w zakładce Nagrywanie. Zatrzymaj je najpierw."
                        return nothing
                    if stream.state != "connected":
                        stream.connect()
                        WORK.update(last_try=now, msg=CONNECTING_MSG)
                        return nothing
                    stream.clear()
                    stream.start_stream()
                    WORK.update(phase="recording", t0=now, last_main=now, msg="", pending=None)
                    return None, ""
                if phase == "recording":
                    stream.stop_stream()
                    time.sleep(0.4)                     # let the last frames arrive
                    pending, gaps = stream.snapshot(), stream.gap_stats()
                    msg = ""
                    if gaps[1] > 300:
                        msg = f"⚠ Luki w danych {gaps[1] / 1000:.1f} s. Najlepiej odrzuć i powtórz serię."
                    else:
                        dur = (pending[-1].t_ms - pending[0].t_ms) / 1000 if len(pending) > 1 else 0
                        if dur < max(1.5, 0.6 * st["reps"]):   # under 0.6 s per planned rep cannot be a full set
                            msg = (f"⚠ Nagranie trwa tylko {dur:.0f} s, za krótko na {st['reps']} powtórzeń. "
                                   "Jeśli to pomyłka, odrzuć i powtórz serię.")
                    WORK.update(phase="review", pending=pending, gaps=gaps, stopped_at=time.time(), last_main=time.time(), msg=msg)
                    return st["reps"], ""
                if phase == "review":
                    if not WORK["pending"]:
                        WORK.update(phase="ready", msg="Brak danych z tej serii. Powtórz ją.")
                        return None, ""
                    if reps is None:
                        WORK["msg"] = "Wpisz liczbę powtórzeń."
                        return nothing
                    _save_step(plan, st, int(reps), notes, WORK["pending"], WORK["gaps"], stream)
                    WORK.update(pending=None, saved_at=time.time(), last_main=time.time(), msg="")
                    nxt = _next_idx(WORK["idx"])
                    if nxt is None:
                        WORK["phase"] = "finished"
                    else:
                        WORK.update(idx=nxt, phase="ready")
                    return None, ""
                return nothing

            if trig == "w-discard" and phase == "review":
                WORK.update(phase="ready", pending=None, msg="Nagranie odrzucone. Powtórz serię.")
                return None, ""

            if trig in ("w-prev", "w-skip") and phase in ("ready", "finished", "paused"):
                step = -1 if trig == "w-prev" else 1
                WORK.update(idx=(WORK["idx"] + step) % len(steps), phase="ready", msg="")
                return nothing

            if trig == "w-restart" and phase in ("ready", "finished", "paused"):
                WORK.update(run=_new_run(), done=set(), log=[], idx=0, phase="ready", saved_at=None, msg="Nowy przebieg planu.")
                return None, ""
        return nothing
