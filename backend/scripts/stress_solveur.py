"""Banc de robustesse du solveur : scénarios aléatoires + ciblés, de bout en bout.

Chaque scénario est écrit dans une base dédiée (salope_sim), puis
generate_schedule (et, pour une partie, generate_proposals) est appelé comme
par l'API. Le planning obtenu est relu en base et passé au crible :

  Invariants durs (doivent tous valoir 0)
    H1  solveur en échec alors qu'un planning valide existe toujours
    H2  bar au-delà de max_personnes (hors cas où les manuels seuls dépassent)
    H3  shift custom au-delà de son max
    H4  affectation auto sur un créneau « pas dispo » / sans réponse
    H5  affectation manuelle modifiée ou supprimée
    H6  plus d'un respo bar sur un créneau
    H7  respo auto donné à un non-candidat (ni bureau ni respo désigné)
    H8  affectation auto d'un membre exclu
    H9  respo auto sur un afterwork
    H10 place au bar laissée vide alors qu'un membre dispo et libre existe
  Qualité (mesurée, comparée avant/après)
    Q1  créneau soirée sans respo alors qu'un candidat y travaille
    Q2  plus longue série d'heures d'affilée ; membres à ≥3 h / ≥4 h / ≥5 h d'affilée
    Q3  « témoin d'iniquité » : A travaille sur s avec ≥3 h de plus que B,
        B dispo « oui » sur s et libre → l'échange était possible.
        Q3_pur n'en garde que les cas sans raison structurelle (A n'est ni
        le seul bureau du créneau, ni son respo).
    Q4  « peut-être » utilisé alors qu'un « oui » libre existait sur le créneau
    Q5  statut solveur (OPTIMAL / FEASIBLE), durée

Sortie : JSON (un enregistrement par planning vérifié).

  docker compose run --rm --no-deps -v ./backend/app:/app/app \
    -v ./backend/scripts:/app/scripts -e SIM_OUT=/app/scripts/out.json \
    backend python -m scripts.stress_solveur [nb_scenarios] [graine_depart]
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
import traceback
from datetime import datetime, timedelta

from ortools.sat.python import cp_model
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    AffinityConstraint, Assignment, AssignmentSourceEnum, AssignmentTypeEnum,
    Availability, AvailabilityStatusEnum, Event, EventTypeEnum, Member,
    ResponsableBar, ShiftCustom, Slot, StatsMemberHeureRelative,
)
from app.services import scheduler as sch

DB_URL = os.getenv("SIM_DATABASE_URL", "postgresql://baruser:barpassword@postgres:5432/salope_sim")

# --------------------------------------------------------------------------
# Capture statut / durée de chaque résolution
# --------------------------------------------------------------------------
_solves: list = []


class _Solver(cp_model.CpSolver):
    def solve(self, model, *a, **k):
        t = time.time()
        st = super().solve(model, *a, **k)
        _solves.append({"status": self.status_name(st), "t": round(time.time() - t, 2)})
        return st


sch.cp_model.CpSolver = _Solver


def _db():
    admin = create_engine(DB_URL.rsplit("/", 1)[0] + "/salope", isolation_level="AUTOCOMMIT")
    name = DB_URL.rsplit("/", 1)[1]
    with admin.connect() as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name}).fetchone():
            c.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    eng = create_engine(DB_URL)
    Base.metadata.create_all(eng)
    return eng, sessionmaker(bind=eng)


def _reset(db):
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    db.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    db.commit()


# --------------------------------------------------------------------------
# Génération de scénarios
# --------------------------------------------------------------------------
MAX_PATTERNS = ["constant", "alterne_5_6", "alterne_2_3", "aleatoire", "rampe", "un_seul"]


def scenario_aleatoire(rng: random.Random, sid: int) -> dict:
    n = rng.choice([1, 2, 3, 4, 5, 6, 6, 8, 8, 10, 12])
    pattern = rng.choice(MAX_PATTERNS)
    if pattern == "constant":
        k = rng.randint(1, 6); maxs = [k] * n
    elif pattern == "alterne_5_6":
        maxs = [5 if s % 2 == 0 else 6 for s in range(n)]
    elif pattern == "alterne_2_3":
        maxs = [2 if s % 2 == 0 else 3 for s in range(n)]
    elif pattern == "aleatoire":
        maxs = [rng.randint(1, 8) for _ in range(n)]
    elif pattern == "rampe":
        maxs = [min(8, 1 + s) for s in range(n)]
    else:
        maxs = [1] * n
    nb = rng.choice([3, 5, 8, 12, 16, 20, 25, 30, 40, 45])
    return {
        "id": sid, "kind": "aleatoire",
        "type": rng.choice(["soiree", "soiree", "afterwork"]),
        "n": n, "maxs": maxs, "pattern": pattern,
        "membres": nb,
        "bureau_frac": rng.choice([0, 0.1, 0.2, 0.3]),
        "respo_designes": rng.choice([0, 0, 1, 2, 4]),
        "densite": rng.choice([0.2, 0.4, 0.6, 0.8, 1.0]),
        "style_dispo": rng.choice(["fenetre", "aleatoire"]),
        "maybe": rng.choice([0, 0.1, 0.3]),
        "sans_reponse": rng.choice([0, 0.1, 0.3]),
        "historique": rng.choice(["aucun", "uniforme", "tres_ecarte", "nouveaux"]),
        "manuels": rng.choice([0, 0, 1, 3, 6]),
        "manuel_respo": rng.random() < 0.5,
        "manuel_hors_dispo": rng.random() < 0.3,
        "manuel_depasse_max": rng.random() < 0.15,
        "manuel_respo_3h": rng.random() < 0.1,
        "exclus": rng.choice([0, 0, 1, 3]),
        "exclu_avec_manuel": rng.random() < 0.15,
        "customs": rng.choice([0, 0, 1, 2]),
        "affinites": rng.choice([0, 0, 1, 3]),
        "propositions": rng.random() < 0.2,
        "seed": rng.randrange(10**9),
    }


def scenarios_cibles(start_id: int) -> list:
    """Cas reproduisant les situations décrites (5/6 alternés, respo manuel…)."""
    base = dict(kind="cible", type="soiree", bureau_frac=0.2, respo_designes=2, densite=0.7,
                style_dispo="fenetre", maybe=0.1, sans_reponse=0.1, historique="tres_ecarte",
                manuel_hors_dispo=False, manuel_depasse_max=False, manuel_respo_3h=False,
                exclus=0, exclu_avec_manuel=False, customs=0, affinites=0, propositions=True)
    out = []
    sid = start_id
    for n in (6, 8, 10):
        for membres in (12, 20, 30):
            for manuels, mr in ((0, False), (4, True), (8, True)):
                for seed in range(2):
                    out.append({**base, "id": sid, "n": n, "pattern": "alterne_5_6",
                                "maxs": [5 if s % 2 == 0 else 6 for s in range(n)],
                                "membres": membres, "manuels": manuels, "manuel_respo": mr,
                                "seed": 1000 * sid + seed})
                    sid += 1
    # Respo manuel posé sur chaque créneau : le solveur ne doit en ajouter aucun
    for n in (4, 6, 8):
        out.append({**base, "id": sid, "n": n, "pattern": "constant", "maxs": [3] * n,
                    "membres": 15, "manuels": 0, "manuel_respo": True, "respo_partout": True,
                    "seed": 77 * sid})
        sid += 1
    # Manuels qui dépassent le max / respo manuel 3 h / exclu avec manuel
    for flag in ("manuel_depasse_max", "manuel_respo_3h", "exclu_avec_manuel"):
        for seed in range(4):
            out.append({**base, "id": sid, "n": 6, "pattern": "alterne_2_3",
                        "maxs": [2 if s % 2 == 0 else 3 for s in range(6)],
                        "membres": 12, "manuels": 3, "manuel_respo": True, "exclus": 1,
                        flag: True, "seed": 991 * sid + seed})
            sid += 1
    return out


def construire(db, sc: dict) -> dict:
    """Écrit le scénario en base ; renvoie les infos nécessaires aux vérifications."""
    rng = random.Random(sc["seed"])
    n = sc["n"]
    etype = EventTypeEnum(sc["type"])
    event = Event(nom=f"S{sc['id']}", date=datetime(2026, 6, 6, 20), type=etype)
    db.add(event); db.flush()
    slots = [Slot(evenement_id=event.id, heure_debut=event.date + timedelta(hours=s),
                  heure_fin=event.date + timedelta(hours=s + 1), heure_relative=s,
                  max_personnes=sc["maxs"][s]) for s in range(n)]
    db.add_all(slots); db.flush()

    membres = []
    for i in range(sc["membres"]):
        bureau = rng.random() < sc["bureau_frac"]
        m = Member(nom=f"N{i}", prenom=f"P{i}", roles=["staff"] + (["bureau"] if bureau else []),
                   shifts_respo_bar_cumules=0)
        membres.append(m)
    db.add_all(membres); db.flush()

    # Historique
    for m in membres:
        h = sc["historique"]
        if h == "aucun":
            continue
        if h == "uniforme":
            staffe = rng.randint(4, 8)
        elif h == "tres_ecarte":
            staffe = rng.choice([0, 1, 2, 10, 25, 40, 60])
        else:  # nouveaux : la moitié n'a rien
            staffe = 0 if rng.random() < 0.5 else rng.randint(5, 30)
        dispo = staffe + rng.randint(0, 30)
        m.shifts_respo_bar_cumules = rng.randint(0, 6) if h != "aucun" else 0
        if staffe or dispo:
            db.add(StatsMemberHeureRelative(membre_id=m.id, type_evenement=etype, heure_relative=0,
                                            fois_disponible=dispo, fois_staffe=staffe))

    # Dispos
    avail = {}
    for m in membres:
        if rng.random() < sc["sans_reponse"]:
            continue
        if sc["style_dispo"] == "fenetre":
            if rng.random() < sc["densite"]:
                lo = rng.randint(0, max(0, n - 1)); hi = rng.randint(lo + 1, n)
            else:
                lo = hi = 0
            dispo_s = {s for s in range(lo, hi)}
        else:
            dispo_s = {s for s in range(n) if rng.random() < sc["densite"]}
        for s in range(n):
            st = ("maybe" if rng.random() < sc["maybe"] else "yes") if s in dispo_s else "no"
            avail[(m.id, s)] = st
            db.add(Availability(evenement_id=event.id, membre_id=m.id, creneau_id=slots[s].id,
                                statut=AvailabilityStatusEnum(st)))

    # Respos désignés
    designes = rng.sample(membres, min(sc["respo_designes"], len(membres)))
    for o, m in enumerate(designes):
        db.add(ResponsableBar(evenement_id=event.id, membre_id=m.id, ordre=o))

    # Shifts custom
    customs = []
    for k in range(sc["customs"]):
        for s in rng.sample(range(n), max(1, n // 2)):
            sc_ = ShiftCustom(evenement_id=event.id, creneau_id=slots[s].id, nom=f"Poste{k}",
                              max_personnes=rng.randint(1, 2))
            db.add(sc_); customs.append(sc_)
    db.flush()

    # Affinités
    for _ in range(sc["affinites"]):
        a, b = rng.sample(membres, 2) if len(membres) >= 2 else (None, None)
        if a and not db.query(AffinityConstraint).filter_by(evenement_id=event.id, membre_a_id=a.id, membre_b_id=b.id).first():
            db.add(AffinityConstraint(evenement_id=event.id, membre_a_id=a.id, membre_b_id=b.id))

    # Exclus
    exclus = [m.id for m in rng.sample(membres, min(sc["exclus"], len(membres)))]

    # Manuels
    manuels = {}  # (slot_idx, member_id) -> (type, shift_custom_id)
    candidats_respo = {m.id for m in membres if "bureau" in m.roles} | {m.id for m in designes}

    def poser(s, mid, typ, scid=None):
        if (s, mid) in manuels:
            return
        manuels[(s, mid)] = (typ, scid)
        db.add(Assignment(creneau_id=slots[s].id, membre_id=mid, type=AssignmentTypeEnum(typ),
                          source=AssignmentSourceEnum.manuel, shift_custom_id=scid))

    respo_par_slot = set()
    for _ in range(sc["manuels"]):
        m = rng.choice(membres); s = rng.randrange(n)
        dispo_ok = avail.get((m.id, s), "no") != "no"
        if not dispo_ok and not sc["manuel_hors_dispo"]:
            continue
        typ = "staff"
        if (etype == EventTypeEnum.soiree and sc["manuel_respo"] and s not in respo_par_slot
                and rng.random() < 0.5):
            typ = "respo_bar"; respo_par_slot.add(s)
        poser(s, m.id, typ)
    if sc.get("respo_partout") and etype == EventTypeEnum.soiree:
        for s in range(n):
            if s in respo_par_slot:
                continue
            m = rng.choice(membres)
            if (s, m.id) not in manuels:
                poser(s, m.id, "respo_bar"); respo_par_slot.add(s)
    if sc["manuel_depasse_max"]:
        s = rng.randrange(n)
        for m in rng.sample(membres, min(len(membres), sc["maxs"][s] + 2)):
            poser(s, m.id, "staff")
    if sc["manuel_respo_3h"] and etype == EventTypeEnum.soiree and n >= 3:
        m = rng.choice(membres)
        for s in range(3):
            if s not in respo_par_slot:
                poser(s, m.id, "respo_bar"); respo_par_slot.add(s)
    if sc["exclu_avec_manuel"] and exclus:
        poser(rng.randrange(n), exclus[0], "staff")
    event.excluded_member_ids = exclus
    db.commit()

    return {
        "event_id": event.id, "slots": [s.id for s in slots], "maxs": sc["maxs"],
        "type": sc["type"], "avail": avail, "exclus": set(exclus), "manuels": manuels,
        "candidats_respo": candidats_respo,
        "bureau": {m.id for m in membres if "bureau" in m.roles},
        "customs": [(c.id, sc_slot, c.max_personnes) for c, sc_slot in
                    ((c, [s.id for s in slots].index(c.creneau_id)) for c in customs)],
        "membres": [m.id for m in membres],
    }


# --------------------------------------------------------------------------
# Vérifications
# --------------------------------------------------------------------------
def verifier(info: dict, asgns: list) -> dict:
    """asgns : liste de dicts {s, mid, type, source, scid}."""
    n = len(info["slots"]); maxs = info["maxs"]; avail = info["avail"]
    v = {k: 0 for k in ("H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9", "H10",
                        "Q1", "Q3", "Q3_pur", "Q4", "run3", "run4", "run5")}
    details = []
    par_slot = {s: [a for a in asgns if a["s"] == s] for s in range(n)}
    travail = {(a["s"], a["mid"]) for a in asgns}
    heures = {}
    for a in asgns:
        heures[a["mid"]] = heures.get(a["mid"], 0) + 1

    # H5 manuels intacts
    trouves = {(a["s"], a["mid"]): (a["type"], a["scid"]) for a in asgns if a["source"] == "manuel"}
    for cle, val in info["manuels"].items():
        if trouves.get(cle) != val:
            v["H5"] += 1; details.append(f"H5 manuel {cle} {val} -> {trouves.get(cle)}")

    for s in range(n):
        bar = [a for a in par_slot[s] if a["scid"] is None]
        manuels_bar = sum(1 for a in bar if a["source"] == "manuel")
        if len(bar) > max(maxs[s], manuels_bar):
            v["H2"] += 1; details.append(f"H2 créneau {s}: {len(bar)}/{maxs[s]} (manuels {manuels_bar})")
        respos = [a for a in bar if a["type"] == "respo_bar"]
        if len(respos) > 1:
            v["H6"] += 1; details.append(f"H6 créneau {s}: {len(respos)} respos ({[a['source'] for a in respos]})")
        for a in par_slot[s]:
            if a["source"] != "auto":
                continue
            if avail.get((a["mid"], s), "no") == "no":
                v["H4"] += 1; details.append(f"H4 membre {a['mid']} créneau {s}")
            if a["mid"] in info["exclus"]:
                v["H8"] += 1; details.append(f"H8 exclu {a['mid']} créneau {s}")
            if a["type"] == "respo_bar":
                if a["mid"] not in info["candidats_respo"]:
                    v["H7"] += 1; details.append(f"H7 non-candidat {a['mid']} respo créneau {s}")
                if info["type"] == "afterwork":
                    v["H9"] += 1
        # H10 place vide au bar avec un membre dispo et libre
        v["places_vides"] = v.get("places_vides", 0) + max(0, maxs[s] - len(bar))
        if len(bar) < maxs[s]:
            libres = [m for m in info["membres"]
                      if avail.get((m, s), "no") != "no" and m not in info["exclus"] and (s, m) not in travail]
            if libres:
                v["H10"] += 1; details.append(f"H10 créneau {s}: {len(bar)}/{maxs[s]}, {len(libres)} libres")
        # Q1 sans respo alors qu'un candidat y travaille au bar
        if info["type"] == "soiree" and not respos and any(a["mid"] in info["candidats_respo"] for a in bar):
            v["Q1"] += 1
        # Q4 maybe utilisé alors qu'un yes libre existe
        yes_libres = [m for m in info["membres"] if avail.get((m, s)) == "yes"
                      and m not in info["exclus"] and (s, m) not in travail]
        if yes_libres and any(a["source"] == "auto" and avail.get((a["mid"], s)) == "maybe" for a in par_slot[s]):
            v["Q4"] += 1
        # Q3 témoin d'iniquité
        bureaux_s = [a for a in par_slot[s] if a["mid"] in info["bureau"]]
        for a in par_slot[s]:
            if a["source"] != "auto":
                continue
            for b in yes_libres:
                if heures.get(a["mid"], 0) >= heures.get(b, 0) + 3:
                    v["Q3"] += 1
                    structurel = a["type"] == "respo_bar" or (
                        a["mid"] in info["bureau"] and len(bureaux_s) == 1 and b not in info["bureau"])
                    if not structurel:
                        v["Q3_pur"] += 1
                    details.append(
                        f"Q3{'' if structurel else '_pur'} créneau {s}: membre {a['mid']} ({heures[a['mid']]} h) "
                        f"alors que {b} ({heures.get(b, 0)} h) dispo et libre")
                    break
    for c_id, c_slot, c_max in info["customs"]:
        on = [a for a in par_slot[c_slot] if a["scid"] == c_id]
        if len(on) > max(c_max, sum(1 for a in on if a["source"] == "manuel")):
            v["H3"] += 1
    # Séries d'heures d'affilée
    plus_longue = 0
    for m in heures:
        run = best = 0
        for s in range(n):
            run = run + 1 if (s, m) in travail else 0
            best = max(best, run)
        plus_longue = max(plus_longue, best)
        v["run3"] += best >= 3; v["run4"] += best >= 4; v["run5"] += best >= 5
    v["plus_longue_serie"] = plus_longue
    h_list = [heures.get(m, 0) for m in info["membres"]
              if m not in info["exclus"] and any(avail.get((m, s), "no") != "no" for s in range(n))]
    v["heures_max"] = max(h_list) if h_list else 0
    v["heures_min_dispos"] = min(h_list) if h_list else 0
    v["details"] = details[:12]
    return v


def lire(db, info) -> list:
    idx = {sid: i for i, sid in enumerate(info["slots"])}
    return [{"s": idx[a.creneau_id], "mid": a.membre_id, "type": a.type.value,
             "source": a.source.value, "scid": a.shift_custom_id}
            for a in db.query(Assignment).filter(Assignment.creneau_id.in_(info["slots"]))]


def executer(Session, sc: dict) -> list:
    res = []
    db = Session()
    try:
        _reset(db)
        info = construire(db, sc)
        base = {k: sc[k] for k in ("id", "kind", "type", "n", "pattern", "membres", "manuels",
                                   "customs", "exclus", "historique", "densite")}
        base["maxs"] = sc["maxs"]

        _solves.clear()
        t = time.time()
        warnings = sch.generate_schedule(db, info["event_id"], excluded_member_ids=list(info["exclus"]))
        duree = time.time() - t
        echec = any(w.type == "solver_failed" for w in warnings)
        r = {**base, "mode": "generate", "H1": int(echec), "duree": round(duree, 2),
             "statut": _solves[-1]["status"] if _solves else "AUCUN"}
        if not echec:
            r.update(verifier(info, lire(db, info)))
        res.append(r)

        if sc.get("propositions"):
            _solves.clear()
            props = sch.generate_proposals(db, info["event_id"], excluded_member_ids=list(info["exclus"]))
            idx = {sid: i for i, sid in enumerate(info["slots"])}
            for p, st in zip(props, _solves):
                asg = [{"s": idx[a["creneau_id"]], "mid": a["membre_id"], "type": a["type"],
                        "source": a["source"], "scid": a["shift_custom_id"]} for a in p["assignments"]]
                pr = {**base, "mode": f"proposition{p['index'] + 1}", "H1": 0, "duree": st["t"],
                      "statut": st["status"], "score": p["score"]}
                pr.update(verifier(info, asg))
                res.append(pr)
            if not props:
                res.append({**base, "mode": "proposition1", "H1": 1, "duree": 0, "statut": "AUCUN"})
            res[0]["nb_propositions"] = len(props)
    except Exception:
        res.append({"id": sc["id"], "mode": "crash", "H1": 1, "erreur": traceback.format_exc()[-800:]})
        db.rollback()
    finally:
        db.close()
    return res


if __name__ == "__main__":
    nb = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    depart = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    cibles = os.getenv("SIM_CIBLES", "1") == "1"
    eng, Session = _db()
    rng = random.Random(depart)
    scs = [scenario_aleatoire(rng, depart + i) for i in range(nb)]
    if cibles:
        scs += scenarios_cibles(100000 + depart)
    out = []
    for k, sc in enumerate(scs):
        out += executer(Session, sc)
        if (k + 1) % 20 == 0:
            print(f"{k + 1}/{len(scs)}", flush=True)
    with open(os.getenv("SIM_OUT", "/app/scripts/out.json"), "w") as f:
        json.dump(out, f)
    print("terminé", len(out), "plannings vérifiés")
