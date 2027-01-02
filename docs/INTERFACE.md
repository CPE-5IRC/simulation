# Piloter une ville Tempo pas à pas

[Simulator](../tempo_simulator/simulator.py) est l’interface Python locale du simulateur. Elle fonctionne sans serveur et sans apprentissage. [Le pilote réactif](../tempo_simulator/control.py) utilise le même moteur. Le transport RabbitMQ et les schémas inter-dépôts du contrat ville restent à définir avec l’équipe. Le code produit ne doit pas importer ce module.

## Exemple exécutable

Depuis le dossier simulation, générer un scénario dans un nouveau dossier avec `uv run python -m tempo_simulator examples/corridor.json scenarios/interface`. Puis utiliser ce code Python.

```python
from tempo_simulator.simulator import Simulator
from tempo_simulator.control import actuated

with Simulator("scenarios/interface", decision=2, save=True) as city:
    frame = city.reset(seed=42)
    while not frame.done:
        actions = {key: actuated(frame.signals[key]) for key in frame.required}
        frame = city.step(frame, actions)
    print(city.metrics())
```

Un pilote central peut construire le dictionnaire à partir de toutes les observations du même instant. Pour des pilotes indépendants, créer une instance par identifiant de carrefour et ne lui transmettre que `frame.signals[key]`. Aucun échange entre voisins n’est implicite.

## Communication entre carrefours

Le paramètre `communication` sélectionne les informations reçues. Le pilote réactif reste local. Pour inspecter les échanges depuis le dossier simulation après génération du scénario ci-dessus, utiliser cet exemple.

```python
from tempo_simulator.simulator import Simulator
from tempo_simulator.control import actuated

with Simulator("scenarios/interface", communication="both") as city:
    frame = city.reset(seed=42)
    while not frame.done and frame.time_s < 60:
        frame = city.step(
            frame, {k: actuated(frame.signals[k]) for k in frame.required}
        )
    for key, slots in frame.neighbors.items():
        for slot in slots:
            print(
                key,
                slot.edge_id,
                slot.kind,
                slot.age_s,
                slot.mask,
                dict(slot.message) if slot.present else None,
            )
```

| Mode | Informations disponibles chez le destinataire |
|---|---|
| `local` par défaut | Aucune boîte de réception, aucun calcul de messages |
| `upstream` | `release` des voisins amont, couleur vers la route et sorties sur voies dédiées ou partagées |
| `downstream` | `downstream` des voisins aval, couleur en sortie de route, sorties, présence amont et éventuelle estimation de file |
| `both` | Les deux directions, y compris sur une route à sens unique |

Passer à chaque pilote uniquement son observation et `frame.neighbors.get(key, ())`. Utiliser les identifiants pour le routage uniquement. Les messages restent internes et ne figurent pas dans `frame.as_message()`. Le mode SUMO natif `fixed=True` accepte seulement `local`.

La topologie expose `junction.movements` avec voie entrante, route sortante et indice de couleur dans le service. Les routes externes servent à distinguer les voies partagées. Seuls les carrefours pilotés directement adjacents échangent. Un vert peut être conditionnel ou partiel. Les sorties partagées sont des possibilités, les sommer entre routes produit des doubles comptes.

[Exchange](../tempo_simulator/neighbors.py) utilise les observations de la même seconde avant les choix, même sur les carrefours verrouillés. La fenêtre couvre les 10 dernières secondes terminées, raccourcie au démarrage. À t = 0, les mesures de fenêtre sont inconnues. La présence est la fraction des secondes où au moins une boucle amont de la route était active. La file estimée reste inconnue sans prévision locale disponible. `slot.mask` distingue les valeurs connues des valeurs manquantes.

Le simulateur livre immédiatement en mémoire. Pour simuler des pertes dans un test, créer un `Exchange(city.topology)` par épisode, appeler `produce(frame.time_s, frame.signals)` à chaque seconde, remettre les paquets choisis avec `receive(source, message)`, puis lire `inboxes()`. Toute mesure de plus de deux secondes est masquée. Un nouvel épisode invalide les anciens messages.

## Observation pour un agent

[LocalView](../tempo_simulator/agent_observation.py) illustre le contrat partagé du dépôt `context/contrats/observation`. Exemple depuis le dossier simulation avec le scénario généré plus haut. Le pilote de démonstration choisit simplement la première action légale.

```python
from tempo_simulator.agent_observation import LocalView
from tempo_simulator.simulator import Simulator

with Simulator("scenarios/interface", communication="both") as city:
    frame = city.reset(seed=42)
    views = {
        k: LocalView(j, upstream=True, downstream=True)
        for k, j in city.topology.items()
    }
    while not frame.done and frame.time_s < 60:
        batch = {}
        for key, view in views.items():
            obs = view.update(frame.signals[key], frame.neighbors.get(key, ()))
            if key in frame.required:
                batch[key] = view.actions[obs.action_mask.index(True)]
        frame = city.step(frame, batch)
```

Recréer les vues après chaque reset. Seul `obs` est destiné au modèle. Pour la référence sans communication, utiliser `Simulator(folder)` et `LocalView(j)`. Les options `arrivals` et `queues` autorisent séparément les prévisions configurées ci-dessous. Les vitesses agrégées et les intentions restent dans [l’expérience C](PRESSION.md) à ce stade.

## Déroulement

- `reset(seed=42)` ouvre SUMO à t = 0 ou interrompt et réinitialise la session précédente. La graine définit le tirage SUMO. La carte et les départs restent ceux du scénario généré. La participation des téléphones a sa propre graine.
- `city.topology` décrit les carrefours pilotés, les services disponibles et les branches entrantes. Chaque branche indique son origine, sa longueur et ses voies. Une origine peut être une entrée du quartier ou un carrefour non piloté. Les distances des boucles sont nominales, bornées par la longueur de la voie.
- `observe()` rend le même instantané immuable sans avancer. `frame.time_s` est le temps simulé. `frame.heartbeat` est vrai toutes les cinq secondes simulées à partir de zéro, sans test de connectivité externe. `city.topology_message()` et `frame.as_message()` produisent des données sérialisables en JSON.
- `frame.signals` contient les observations locales, y compris les feux temporairement verrouillés. Voir [les capteurs et phases](SIGNALS.md). Les mesures cachées de SUMO et les messages GPS individuels restent hors des observations.
- `frame.required` donne les identifiants qui demandent un choix. Le prochain lot doit couvrir exactement ces identifiants. Utiliser un dictionnaire vide si aucun choix n’est requis. Les actions locales autorisées sont dans `obs.legal`. KEEP vaut −1, REST vaut −2, tout indice positif ou nul désigne un service de ce carrefour. Quand un seul choix est possible, le simulateur l’applique directement.
- `step(frame, actions)` vérifie l’identité de l’instantané et la totalité du lot avant d’appliquer les décisions. Une erreur de commande laisse la même seconde disponible pour correction. Un appel valide avance toujours d’une seconde. Les choix ordinaires reviennent toutes les deux secondes par défaut, avec réveil immédiat en cas de demande au repos ou de contrainte de délai. Les transitions et dégagements restent imposés.
- `frame.done` signale la fin de la demande et de la vidange, ou l’expiration de la durée maximale. La dernière trame est vide. `metrics()` donne alors une copie du rapport final, avec les éventuels trajets inachevés. Une fermeture anticipée ne publie pas de résultat incomplet.
- Le mode normal avance aussi vite que possible. `realtime=True` attend l’échéance de chaque seconde sur une horloge monotone. Une politique lente peut prendre du retard. Une seule session libsumo par processus. Utiliser le bloc `with` pour garantir sa fermeture.
- `fixed=True` laisse le programme natif SUMO conduire les feux. Les trames ne demandent aucune commande. Le raccourci `run(folder, policy=None)` conserve cette référence.

## Estimations optionnelles

Les tables calibrées sont locales dans `scenarios/estimates`. Pour les reconstruire, exécuter `uv run python -m validation.validate_estimation` pour les arrivées et `uv run python -m validation.validate_queues` pour les files. La campagne ciblée ne remplace pas les tables. Les modèles absents ou un taux non calibré provoquent une erreur explicite.

```python
from pathlib import Path
from tempo_simulator.forecasts import Forecasts
from tempo_simulator.mobile import MobileConfig
from tempo_simulator.simulator import Simulator

city = Simulator(
    "scenarios/interface",
    mobile=MobileConfig(percent=25, period_s=5, seed=0, sigma_m=5),
    forecasts=Forecasts(Path("scenarios/estimates"), arrivals=True, queues=True),
)
```

Utiliser le même cycle que ci-dessus avec `with city:`. Sans option `forecasts`, le tuple `obs.forecasts` est vide. Sinon, il contient un élément par branche identifiée par `edge`. Les champs désactivés et les 30 premières secondes valent `None`. Une valeur nulle reste ainsi distincte d’une mesure indisponible.

| Champ | Sens |
|---|---|
| `arrival_10s` | Probabilité d’au moins une entrée sur la boucle amont pendant les 10 prochaines secondes |
| `queue_fraction` | Fraction estimée de la longueur de la rue occupée par la file arrêtée la plus longue, entre 0 et 1 |

Sans mobile ou avec 0 % de participation, les estimations proviennent des boucles. Les tables combinées existent pour 10, 25, 50 et 100 % à 5 ou 10 s. Le bruit GPS est désactivé par défaut. Utiliser un écart-type de 5 m par axe pour reproduire le protocole de calibration. Le pilote réactif ignore les estimations et constitue un témoin.

```powershell
uv run python -m tempo_simulator.control scenarios/interface --forecast both --mobile-percent 25 --mobile-period 5 --mobile-sigma 5
```

Les valeurs `arrivals`, `queues` et `both` sélectionnent les champs sur la ligne de commande. Ajouter `--realtime` pour la cadence murale. Les hypothèses, limites et résultats sont décrits dans [l’étude mobile](MOBILE.md).
