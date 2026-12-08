"""Simule une saison de soirées pour mesurer l'équité du solveur dans la durée.

Chaque soirée : dispos aléatoires (profils assidus / occasionnels, début ou fin
de soirée), résolution avec le vrai _solve, puis mise à jour des compteurs
comme publish(). Six nouveaux arrivent en cours de saison.

Mesure : pour chaque membre, heures reçues / part équitable (part des heures à
pourvoir proportionnelle à ses heures dispo, soirée par soirée). Le CV de ce
rapport (écart-type / moyenne) vaut 0 si chacun reçoit exactement sa part ;
il doit baisser ou rester stable au fil de la saison, pas monter.

Lancement (stack docker démarrée, sans DB) :
  docker compose run --rm --no-deps -v ./backend/app:/app/app \
    -v ./backend/scripts:/app/scripts backend python -m scripts.simulation_saison
"""
import random
import statistics
import time
from datetime import datetime, timedelta

from ortools.sat.python import cp_model

from app.models.models import Event, EventTypeEnum, Member, Slot
from app.services import scheduler as sch

N_SLOTS, MAX_PERS = 8, 3      # soirée 22h-6h, 3 au bar
N_EVENTS = 24
N_MEMBERS, N_BUREAU, N_NEW, NEW_AT = 30, 5, 6, 10
SEEDS = (1, 2, 3)

_statuts = []


class _Solver(cp_model.CpSolver):
    """Note le statut (OPTIMAL / FEASIBLE) et la durée de chaque résolution."""

    def solve(self, model, *a, **k):
        t = time.time()
        st = super().solve(model, *a, **k)
        _statuts.append((self.status_name(st), time.time() - t))
        return st


sch.cp_model.CpSolver = _Solver


def _dispos(rng, profil):
    assiduite, pref = profil
    if rng.random() > assiduite:
        return {}
    if pref == "debut":
        lo, hi = 0, rng.randint(3, 5)
    elif pref == "fin":
        lo, hi = rng.randint(3, 5), N_SLOTS
    else:
        lo = rng.randint(0, 2)
        hi = rng.randint(lo + 3, N_SLOTS)
    return {
        s: ("maybe" if rng.random() < 0.1 else "yes") if lo <= s < hi else "no"
        for s in range(N_SLOTS)
    }


def saison(seed):
    rng = random.Random(seed)
    membres = [
        Member(id=i + 1, prenom=f"M{i + 1:02d}", nom="", shifts_respo_bar_cumules=0,
               roles=["staff"] + (["bureau"] if i < N_BUREAU else []))
        for i in range(N_MEMBERS + N_NEW)
    ]
    profils = {
        m.id: (rng.choice([0.9, 0.9, 0.7, 0.5, 0.3]), rng.choice(["debut", "fin", "tout", "tout"]))
        for m in membres
    }
    staffe = {m.id: 0 for m in membres}
    dispo = {m.id: 0 for m in membres}
    du = {m.id: 0.0 for m in membres}
    nb_dispo = {m.id: 0 for m in membres}
    courbe = []
    for e in range(N_EVENTS):
        actifs = membres[: N_MEMBERS + (N_NEW if e >= NEW_AT else 0)]
        event = Event(id=e + 1, nom=f"S{e}", type=EventTypeEnum.soiree,
                      date=datetime(2026, 1, 1, 22) + timedelta(days=7 * e))
        slots = [
            Slot(id=s + 1, heure_relative=s, max_personnes=MAX_PERS,
                 heure_debut=event.date + timedelta(hours=s),
                 heure_fin=event.date + timedelta(hours=s + 1))
            for s in range(N_SLOTS)
        ]
        avail = {
            (m.id, s): st for m in actifs for s, st in _dispos(rng, profils[m.id]).items()
        }
        eligibles = [m for m in actifs if any(avail.get((m.id, s), "no") != "no" for s in range(N_SLOTS))]
        ctx = sch._Context(
            event=event, slots=slots, member_map={m.id: m for m in membres}, avail=avail,
            total_fois_staffe=dict(staffe), total_fois_dispo=dict(dispo),
            affinity_set=set(), respo_order={}, manual={}, customs=[],
            eligible_members=eligibles, member_idx={m.id: i for i, m in enumerate(eligibles)},
        )
        sol = sch._solve(ctx, max_time=15.0)

        # publish() : compteurs
        h_dispo = {m.id: sum(avail.get((m.id, s), "no") != "no" for s in range(N_SLOTS)) for m in eligibles}
        total = sum(h_dispo.values())
        for m in eligibles:
            dispo[m.id] += h_dispo[m.id]
            nb_dispo[m.id] += 1
            du[m.id] += N_SLOTS * MAX_PERS * h_dispo[m.id] / total
        for asgns in sol.assignments:
            for a in asgns:
                staffe[a.member_id] += 1
                if a.asgn_type == "respo_bar":
                    membres[a.member_id - 1].shifts_respo_bar_cumules += 1

        if (e + 1) % 6 == 0:
            r = [staffe[m] / du[m] for m in du if nb_dispo[m] >= 2]
            courbe.append(statistics.pstdev(r) / statistics.mean(r))
    return courbe


if __name__ == "__main__":
    courbes = [saison(seed) for seed in SEEDS]
    moy = [statistics.mean(c) for c in zip(*courbes)]
    optimal = sum(s == "OPTIMAL" for s, _ in _statuts) / len(_statuts)
    print("CV reçu/dû après 6/12/18/24 soirées : " + " / ".join(f"{v:.3f}" for v in moy))
    print(f"résolutions optimales : {optimal:.0%}, durée moy {statistics.mean(t for _, t in _statuts):.1f}s, "
          f"max {max(t for _, t in _statuts):.1f}s")
