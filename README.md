# simulation

Outil interne, hors produit. Il simule une ville avec ses voitures, ses piétons, ses feux et ses capteurs, et sert à entraîner les contrôleurs d'`engine`. En démo, il jouera le rôle de la ville réelle.

La simulation ne connaît ni le RL, ni RabbitMQ, ni `engine`.

## Démarrer

```bash
uv sync
uv run pytest
```

```python
from tempo_sim import Demand, Simulation, grid

net = grid(2, 3, protected_left=True)
sim = Simulation(net, Demand.uniform(net, vehicles=400, pedestrians=100), cities=16)
view = sim.advance(orders=None, seconds=60)  # sans ordre, chaque carrefour suit son plan fixe
print(view.numpy()["stopped"].shape, sim.metrics()["arrived"])
```

`cities` villes identiques avancent en même temps, chacune avec sa graine. La même graine redonne la même demande et les mêmes conducteurs, quels que soient les ordres envoyés aux feux.

## Importer un quartier de Lyon

```bash
uv run tempo-district configs/lyon6.toml districts/lyon6
```

La commande lit les rues dans OpenStreetMap, en déduit les carrefours, les voies, les mouvements et les phases, puis cale le trafic sur les comptages Criter du Grand Lyon. Elle écrit `network.json`, `demand.json` et `report.json`. Les fichiers téléchargés sont gardés dans `data/`, il suffit de les effacer pour les rafraîchir.

Un nouveau quartier demande un nom, une zone et des heures.

```toml
name = "lyon6"
bbox = [45.7672, 4.8405, 45.7735, 4.8520] # sud, ouest, nord, est
hours = [8]

[roads]
left_lane = 3                        # voies à partir desquelles une file est réservée à gauche
edge_lanes = { "n25310831>n25316176" = 2 } # corriger OpenStreetMap, rue par rue

[plans]
cycle = 90.0                         # durée du cycle des feux, s
```

Tous les autres réglages et leur valeur par défaut sont dans les classes `RoadConfig`, `CountConfig`, `CalibrationConfig`, `PlanConfig` et `CheckConfig` de `tempo_sim/city`.

### Plans de feux

Les plans réels de Lyon ne sont pas publiés, ils sont donc calculés. Tous les carrefours partagent le même cycle. Le vert de chaque phase suit la voie la plus chargée qu'elle sert. Le départ de chaque carrefour est ensuite décalé pour que les véhicules partis d'un feu trouvent le suivant au vert, comme le fait la méthode TRANSYT. Une avenue à chaussées séparées se traverse à pied en deux temps, avec un refuge au milieu.

C'est ce plan que suit la ville tant qu'aucun ordre n'arrive, et c'est lui qui sert de référence aux contrôleurs d'`engine`.

### Résultat sur Lyon 6e, de 8 h à 9 h

L'écart est mesuré par le [GEH](https://en.wikipedia.org/wiki/GEH_statistic), usuel en ingénierie du trafic. Sous 5, le débit est considéré comme bien reproduit. La cible habituelle est de 85 % des comptages.

| Débit comparé aux 21 rues comptées | GEH < 5 | GEH médian |
| -- | -- | -- |
| Calage, sans simuler | 86 % | 0,0 |
| Rue cachée pendant le calage | 52 % | 3,7 |
| Trafic simulé | 67 % | 2,7 |

Le quartier simulé reste donc trop chargé à l'heure de pointe. Avec les plans de feux estimés, environ 1 000 trajets sur 6 100 ne sont pas terminés à la fin de l'heure, et la moitié attend encore à l'entrée du pont de Lattre. Les poids des rues, la file de gauche et le cycle de 90 s ont été choisis sur ces mêmes comptages, l'écart réel ailleurs est sans doute plus grand.

## Conducteurs, vitesses et rouge au repos

Chaque conducteur choisit sa vitesse libre autour d'une moyenne qui dépend de la limite. Une partie d'entre eux accélère en voyant un feu vert ou orange à moins de 100 m. Les caméras donnent la vitesse la plus élevée de leur zone.

`with_rest(network)` ajoute à chaque carrefour une phase où tous les feux sont rouges. Un contrôleur peut la demander quand personne n'approche. Le contrôleur local réveille ensuite le carrefour, avec le vert 2 s avant l'arrivée d'un véhicule qui roule à la limite. Un véhicule trop rapide n'est pris en compte qu'une fois revenu à la limite. Un feu ne passe jamais au rouge devant quelqu'un pour aller au repos.

| Réglage de `[driver]` | Valeur | Origine |
| -- | -- | -- |
| Vitesse libre à 50 km/h | 47,9 km/h en moyenne, écart type de 15,5 % | [ONISR 2024](https://www.onisr.securite-routiere.gouv.fr/sites/default/files/2026-02/Obs_vitesses_2024_0.pdf), centre-ville de nuit |
| Vitesse libre à 30 km/h | 33 km/h en moyenne | Hypothèse. Les [mesures britanniques à 20 mph](https://roadsafetygb.org.uk/news/speed-limit-compliance-increases-in-2024/) donnent 1,2 fois la limite, sur des sites jugés atypiques |
| Conducteurs qui accélèrent au vert | 30 %, de 15 % | Hypothèse, aucune mesure trouvée |
| Conducteurs distraits au rouge | 15 % des arrêts, 2 s de retard en moyenne | [Relevés au bord des routes](https://www.tots.upol.cz/artkey/tot-202203-0001_characterizing-technology-s-influence-on-distractive-behavior-at-signalized-intersections.php) et [étude de Floride](https://rosap.ntl.bts.gov/view/dot/72360/dot_72360_DS1.pdf) |

Le Cerema réserve le feu « vert récompense » aux rues hors carrefour et hors passage piéton (fiche 37, 2021). Le rouge au repos à un carrefour est donc étudié ici en simulation, sa conformité reste à vérifier dans l'IISR.

## Énergie et demande variable

`metrics()` donne la distance parcourue et l'énergie consommée si toutes les voitures roulaient à l'essence, ou à l'électrique. Le calcul part des forces sur une voiture moyenne (`EnergyConfig`) : inertie, roulement, air, ralenti du moteur, et récupération au freinage pour l'électrique. Les véhicules qui attendent d'entrer comptent aussi. Les paramètres sont des ordres de grandeur, ils servent à comparer des contrôleurs et non à prédire une consommation réelle.

`Demand.variation` change le débit de chaque entrée d'un jour à l'autre. Le plan fixe, lui, ne connaît que la moyenne.

## Revoir une simulation

```python
from tempo_sim.viewer import Recorder, write

recorder = Recorder(sim, "Plan fixe")
for _ in range(600):
    sim.advance(None, seconds=1)
    recorder.capture()
write("replay.html", [recorder], "Lyon 6e, 8 h")
```

Le fichier s'ouvre dans un navigateur, sans serveur. Il montre les véhicules, les feux et les piétons, à la vitesse voulue. Avec plusieurs enregistrements du même réseau, les villes s'affichent côte à côte.

## Organisation

| Module | Rôle |
| -- | -- |
| `simulation.py` | Interface publique : `reset`, `advance`, `observe`, `metrics`, `set_closed` |
| `config.py` | Tous les réglages, modifiables par un fichier TOML |
| `demand.py` | Débits d'entrée, trajets ou taux de tournants |
| `network/` | Description du réseau, grilles générées, tables de calcul |
| `city/` | Import d'OpenStreetMap, comptages Criter, calage du trafic, plans de feux |
| `viewer/` | Enregistrement et replay dans un fichier HTML |
| `geometry.py` | Forme des rues, des voies et des trajectoires |
| `core/traffic.py` | Conducteurs, changements de voie, entrées dans la ville |
| `core/signals.py` | Contrôleur local de chaque carrefour |
| `core/pedestrians.py` | Arrivées, attente et traversée des piétons |
| `core/load.py` | Charge réelle de chaque carrefour, pour la récompense et les mesures |
| `core/sensors.py` | Caméras, boucles, erreurs, latence et pannes |

Le calcul utilise [NVIDIA Warp](https://nvidia.github.io/warp/). Le même code tourne sur le processeur d'un Mac et sur une carte NVIDIA.

## Ce qui est vérifié par les tests

- Aucune voiture ne disparaît, ne se superpose à une autre ni ne croise une trajectoire en conflit.
- Vert minimal, jaune, dégagement, attente maximale, repli et reprise sont respectés, même avec des ordres absurdes.
- Le débit au vert est de 1 200 à 1 400 véhicules par heure et par voie, et il passe environ 3 véhicules dans les 10 premières secondes ([Cerema](https://cerema.fr/fr/system/files/documents/2017/10/cerema_pcitcv_oct2016_note_synthese_debit_saturation_cle76df75.pdf)).
- Une rue sans priorité laisse passer le débit prévu par le Highway Capacity Manual, à 20 % près.
- Un carrefour où les priorités s'enchaînent ne se bloque pas.
- Les rues, les sens uniques, les interdictions de tourner et les feux d'une petite carte sont bien importés, et le calage retrouve des comptages connus.
- Les feux d'une rue sont décalés du temps de trajet entre deux carrefours.
- Les vitesses libres suivent la distribution mesurée par l'ONISR à 50 km/h.
- Le rouge au repos garde les temps de dégagement, et réduit les excès de vitesse.
- Le replay contient exactement l'état de la simulation.
- Le retard à un feu isolé est à moins de 20 % de la formule de Webster, avec des conducteurs attentifs comme elle le suppose.
- La consommation reste plausible à vitesse stable, et augmente avec les arrêts.

## Limites connues

- Les plans de feux de Lyon ne sont pas publiés. Ceux des quartiers importés sont estimés à partir du trafic.
- Criter publie le débit moyen d'un jour ouvré et l'heure de pointe de chaque capteur. Le débit des autres heures est supposé égal à 7 % de la journée.
- Les trajets sont une estimation. Plusieurs répartitions donnent les mêmes comptages.
- Le nombre de piétons n'est pas calé sur des mesures.
- Un seul type de véhicule, ni bus, ni vélo, ni tram.
- Les taux d'erreur des capteurs sont des hypothèses.
- La vitesse libre à 30 km/h et la part des conducteurs qui accélèrent au vert sont des hypothèses.
- La vitesse sur GPU n'a pas encore été mesurée.

## Sources des modèles

- Conducteurs : [Treiber et Kesting, 2017](https://arxiv.org/abs/1708.06952).
- Règles des feux : [IISR, 6e partie](https://equipementsdelaroute.cerema.fr/IMG/pdf/iisr_6epartie_vc_20250904.pdf) et [guide de la Métropole de Lyon](https://labdesespacespublics.grandlyon.com/app/uploads/2024/01/Guide-de-conception-des-carrefours-a-feux_v1b_compressed-1.pdf).

## Données

- Rues : © les contributeurs d'[OpenStreetMap](https://www.openstreetmap.org/copyright), licence ODbL. Elle s'applique aussi aux fichiers `districts/*/network.json`.
- Comptages : Criter, Métropole de Lyon, couche `pvo_patrimoine_voirie.pvocomptagecriter` de [data.grandlyon.com](https://data.grandlyon.com).
- Méthode de calage : Van Zuylen et Willumsen, 1980, *The most likely trip matrix estimated from traffic counts*.
