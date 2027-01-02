# Mesurer le coût collectif d’une seconde de circulation

La récompense est désactivée par défaut. Pour l’activer, fournir [RewardConfig](../tempo_simulator/reward.py) au simulateur. La formule et la convention temporelle figurent dans `context/contrats/recompense/README.md`.

```python
from math import isclose
from tempo_simulator.control import actuated
from tempo_simulator.reward import RewardConfig
from tempo_simulator.simulator import Simulator

with Simulator("scenarios/interface", reward=RewardConfig()) as city:
    frame = city.reset(seed=42)
    total = 0.0
    while not frame.done:
        actions = {k: actuated(frame.signals[k]) for k in frame.required}
        frame = city.step(frame, actions)
        total += city.last_reward.value
    report = city.metrics()["reward"]
    assert isclose(total, report["return"], abs_tol=1e-8)
    print(total, report["truncated"])
```

`last_reward` vaut `None` au reset ou sans configuration. Après un pas réussi, il contient le temps atteint, les effectifs encore en trajet, les deux suppléments et la valeur collective. Le dernier pas compte. Rien ne remonte dans `frame.signals`, `frame.neighbors` ou les observations RL. L’activation ajoute un relevé de vitesse individuel par seconde. Aucun besoin de cette collecte pour exécuter une politique déjà entraînée.

Avec les paramètres proposés, chaque trajet dû et encore ouvert coûte 1 par seconde. Une seconde à l’arrêt ou en attente d’insertion ajoute `wait_weight × min(attente_cumulée, cap_s) / ramp_s`. Les valeurs par défaut sont 1, 120 s et 60 s respectivement. Utiliser `RewardConfig(wait_weight=0)` pour le seul temps dans le système.

Le rapport par catégorie couvre tous les trajets demandés, y compris les attentes nulles et les durées partielles. `max_wait_s` est une attente cumulée par trajet. Le compteur historique `max_ped_stop_s` mesure un arrêt piéton continu. Ils peuvent différer.

## Voitures au pas

Par défaut, toute seconde à **5 km/h ou moins** compte comme attente automobile. Pour tester 3 km/h, utiliser `RewardConfig(vehicle_wait_kmh=3)`. Les piétons gardent leur seuil strict de 0,1 m/s. Ce changement ne touche ni les boucles, ni les phases, ni les étiquettes des études précédentes. Les [détecteurs de file E2 de SUMO](https://sumo.dlr.de/docs/Simulation/Output/Lanearea_Detectors_%28E2%29.html) utilisent aussi un seuil de vitesse par défaut de 5 km/h. Ici, on échantillonne chaque seconde sans imposer de durée minimale ni de distance entre véhicules.

Lancer `uv run --with numpy -m validation.validate_creeping` pour reproduire la comparaison des seuils (local). Sur 54 simulations et 15 057 trajets automobiles, secondes moyennes supplémentaires comptabilisées par trajet par rapport à l’ancien seuil strict de 0,1 m/s, à trajectoires identiques.

| Demande en véhicules/h | 1 km/h | 3 km/h | 5 km/h |
|---|---:|---:|---:|
| 600 | 1,17 | 2,48 | 3,32 |
| 2 100 | 2,61 | 6,30 | 8,69 |
| 4 500 | 6,39 | 15,79 | 21,43 |

À 5 km/h, 17 262 des 245 481 secondes ajoutées (7,0 %) suivent un arrêt strict au pas précédent, sur une approche verte au moment de la mesure et avec dépassement de 5 km/h au pas suivant. Cet indicateur ne couvre qu’une partie des redémarrages. Le seuil reste une hypothèse. Comparer les futurs agents avec une définition fixe des indicateurs de test.

## Audit sans apprentissage

Lancer `uv run --with numpy -m validation.validate_reward` depuis simulation. Le [script](../validation/validate_reward.py) écrit les résultats à 5 km/h (local). Les quatre poids sont recalculés sur les mêmes trajectoires, sans réentraîner de politique. À ce seuil, les attentes auto moyennes sont de 73,7 s pour le réactif, 77,0 s pour la priorité piétonne et 210,1 s pour le cyclique. Les quatre poids donnent le même classement en nombre de victoires. Les résultats piétons et les temps bruts dans le système sont identiques à ceux de l’audit initial.

### Audit historique à moins de 0,1 m/s

Les résultats initiaux (local) et le tableau ci-dessous utilisent l’ancien seuil.

Six cartes générées, trois demandes de 600, 2 100 ou 4 500 véhicules/h et 240 piétons/h. Départs pendant 420 s, puis vidange jusqu’à 3 600 s supplémentaires. Les 54 simulations se terminent sans collision, téléportation ni trajet inachevé. Avec une limite initiale de 900 s de vidange, quatre simulations cycliques étaient tronquées.

| Pilote | Attente auto moyenne | P95 auto | Attente piétonne moyenne | P95 piéton |
|---|---:|---:|---:|---:|
| Réactif | 64,8 s | 161,3 s | 18,4 s | 43,5 s |
| Priorité piétonne | 67,4 s | 168,8 s | 9,9 s | 25,9 s |
| Cyclique | 195,4 s | 466,8 s | 28,4 s | 62,8 s |

Chaque colonne est une moyenne des 18 statistiques par scénario. Le pilote de priorité piétonne conserve les règles du réactif et donne la priorité aux appels piétons lors du choix du prochain service.

Le passage du poids 0 à 1 change le gagnant sur une seule configuration, la grille à 4 500 véhicules/h. Le coût de temps seul favorise le réactif (138 477 contre 140 990). Avec le supplément, la priorité piétonne l’emporte (248 311 contre 249 275). Elle réduit l’attente piétonne moyenne de 25,7 à 12,6 s et l’attente auto moyenne de 147,2 à 146,0 s. L’attente auto maximale monte toutefois de 449 à 477 s. Le coût ne garantit donc pas à lui seul un plafond individuel.

Les [tests](../tests/test_reward.py) couvrent entre autres le départ tardif, l’équité à attente totale égale, le redémarrage, la troncature et l’invariance du retour avec ou sans téléphones pour des actions identiques.
